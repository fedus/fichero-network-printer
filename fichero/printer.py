"""Drives one connected printer: flow control, waiting for the user, and errors. Knows nothing about Bluetooth."""

import asyncio
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from . import protocol
from .protocol import Fault, Paper, PrinterFault, Raster

COMMAND_S = 5
DATA_S = 60
FAULT_S = 5
BUSY_S = 60
SETTLE_S = 120


@dataclass
class Reply:
    """An answer of the printer."""

    data: bytes


@dataclass
class Flow:
    """How much may be sent."""

    data: bytes


class Lost:
    """The connection ended."""


class Link(Protocol):
    events: "asyncio.Queue[Reply | Flow | Lost]"
    max_packet: int

    async def send(self, packet: bytes) -> None:
        """Hands over a packet. Raises PrinterFault if the connection is down."""


@dataclass
class Transfer:
    """How the image data of a page went over the air."""

    size: int = 0
    seconds: float = 0
    longest_pause: float = 0
    packets: int = 0
    packet_size: int = 0
    waited: float = 0  # for the printer to accept more


def never() -> bool:
    return False


class Printer:
    """Must not be used by two tasks at once."""

    def __init__(self, link: Link):
        self._link = link
        self._credits = 0
        self._packet = 185
        self._landed = False
        self._lost = False
        self._fault: Fault | None = None
        self._replies: deque[bytes] = deque()
        self._last_sent = 0.0
        self._longest_pause = 0.0
        self._waited = 0.0
        self._packets = 0
        self.transfer = Transfer()

        # How long to wait for paper, for the cover to be closed or for the head to cool down, instead of failing.
        self.paper_wait = 0.0
        # Called with the reason when a page has to wait for the user, and with None when it goes on.
        self.on_waiting: Callable[[Fault | None], None] = lambda fault: None

    async def check_ready(self, is_cancelled: Callable[[], bool] = never) -> bool:
        """Waits until the printer is idle, and raises if it can't print. Returns False if cancelled."""
        paper_end = time.monotonic() + self.paper_wait
        end = time.monotonic() + BUSY_S
        waiting: Fault | None = None
        silent = 0
        while True:
            status = await self._query_status()
            if status is None:
                silent += 1
                if silent == 3:
                    raise PrinterFault(Fault.SILENT)
                continue
            silent = 0
            problem = protocol.status_fault(status)
            if problem:
                if time.monotonic() >= paper_end:
                    raise PrinterFault(problem)
                if is_cancelled():
                    return False
                if problem != waiting:
                    waiting = problem
                    self.on_waiting(problem)
                await self._reply(0.5)
                end = time.monotonic() + BUSY_S
                continue
            if not status & protocol.STATUS_BUSY:
                self._fault = None
                if waiting:
                    self.on_waiting(None)
                return True
            if time.monotonic() >= end:
                raise PrinterFault(Fault.SILENT)
            await self._reply(0.5)

    async def print_page(
        self, page: Raster, paper: Paper, density: int, is_cancelled: Callable[[], bool] = never
    ) -> bool:
        """Returns False if the page was cancelled."""
        data = bytearray(protocol.image_command(page))
        if is_cancelled() or not await self.check_ready(is_cancelled):
            return False
        await self._ask(protocol.density_command(density), 1.5)
        # The manufacturer's app uses a different order for sheets and rolls.
        if paper == Paper.SHEET:
            await self._ask(protocol.paper_command(paper), 0.6)
            await self._send(protocol.WAKE)
            await self._ask(protocol.START, 0.6)
        else:
            await self._ask(protocol.START, 0.6)
            await self._send(protocol.WAKE)
            await self._ask(protocol.paper_command(paper), 0.6)

        self._replies.clear()
        self._landed = False
        start = self._last_sent = time.monotonic()
        self._longest_pause = self._waited = 0.0
        self._packets = 0
        cancelled = False
        sent = 0
        while sent < len(data):
            # The printer waits for all the announced rows: the rest of a cancelled page has to be sent as blanks.
            if not cancelled and sent > protocol.IMAGE_HEADER_BYTES and is_cancelled():
                cancelled = True
                data[sent:] = bytes(len(data) - sent)
            end = min(sent + self._packet * 7, len(data))
            await self._send(bytes(data[sent:end]), DATA_S)
            sent = end
        self.transfer = Transfer(
            len(data),
            time.monotonic() - start,
            self._longest_pause,
            self._packets,
            min(self._packet, self._link.max_packet),
            self._waited,
        )
        if paper == Paper.SHEET:
            await self._send(protocol.NEXT_SHEET)
        self._replies.clear()
        await self._send(protocol.STOP)
        await self._settle(paper)
        return not cancelled

    async def feed_roll_end(self, last_page: Raster, paper: Paper, density: int) -> None:
        """Leaves a small margin after the last page on a roll, unless the page already ends with one."""
        rows = protocol.ROLL_END_ROWS - last_page.blank_rows_at_end
        if rows > 0:
            await self.print_page(Raster(bytes(rows * protocol.ROW_BYTES)), paper, density)

    async def _settle(self, paper: Paper) -> None:
        """Waits for the page to come out.

        On a roll the printer answers OK or AA. With sheets it doesn't: it stays busy while the paper moves, then sends
        FE nn and is idle again.
        """
        end = time.monotonic() + SETTLE_S
        idle = 0
        while time.monotonic() < end:
            turn = time.monotonic() + 0.5
            while (reply := await self._reply(turn - time.monotonic())) is not None:
                if protocol.is_done(reply):
                    return
                status = reply[0] if len(reply) == 1 else None
                failure = protocol.fault_frame(reply)
                if failure is None and status is not None:
                    failure = protocol.status_fault(status)
                if failure == Fault.PAPER and paper == Paper.SHEET:
                    # That was the last sheet of the stack, it did come out. The next page reports the missing paper.
                    return
                # All of the page was accepted, so a hot printer just needs a pause. The next page waits for it.
                if failure and failure != Fault.HOT:
                    raise PrinterFault(failure)
                if status is not None:
                    idle = 0 if status & protocol.STATUS_BUSY else idle + 1
            if self._landed or idle >= 2:
                return
            await self._send(protocol.STATUS)
        raise PrinterFault(Fault.SILENT)

    async def _query_status(self) -> int | None:
        self._replies.clear()
        await self._send(protocol.STATUS)
        end = time.monotonic() + 1
        while (reply := await self._reply(end - time.monotonic())) is not None:
            if len(reply) == 1 and not protocol.is_done(reply):
                return reply[0]
        return None

    async def _ask(self, command: bytes, wait: float) -> bytes | None:
        self._replies.clear()
        await self._send(command)
        return await self._reply(wait)

    async def _reply(self, wait: float) -> bytes | None:
        end = time.monotonic() + wait
        while not self._replies:
            if not await self._pump(end - time.monotonic()):
                return None
        return self._replies.popleft()

    async def _send(self, data: bytes, patience: float = COMMAND_S) -> None:
        """One credit pays for one packet. Sending without a credit makes the printer drop data without a word."""
        sent = 0
        while sent < len(data):
            start = time.monotonic()
            while await self._pump(0):
                pass  # take in what already arrived
            while self._credits == 0:
                waited = time.monotonic() - start
                if self._fault and self._fault != Fault.HOT and waited >= FAULT_S:
                    raise PrinterFault(self._fault)
                if waited >= patience:
                    raise PrinterFault(self._fault or Fault.SILENT)
                await self._pump(0.25)
            self._waited += time.monotonic() - start
            end = min(sent + min(self._packet, self._link.max_packet), len(data))
            self._credits -= 1
            self._packets += 1
            await self._link.send(data[sent:end])
            now = time.monotonic()
            self._longest_pause = max(self._longest_pause, now - self._last_sent)
            self._last_sent = now
            sent = end

    async def _pump(self, wait: float) -> bool:
        """Handles the next event, returns False if there was none in time."""
        if self._lost:
            raise PrinterFault(Fault.LOST)
        try:
            if wait > 0:
                event = await asyncio.wait_for(self._link.events.get(), wait)
            else:
                event = self._link.events.get_nowait()
        except (TimeoutError, asyncio.QueueEmpty):
            return False
        match event:
            case Flow(data):
                self._grant(data)
            case Reply(data) if len(data) == 2 and data[0] == 0xFE:
                self._landed = True
            case Reply(data):
                self._fault = protocol.fault_frame(data) or self._fault
                self._replies.append(data)
            case _:
                self._lost = True
                raise PrinterFault(Fault.LOST)
        return True

    def _grant(self, data: bytes) -> None:
        """ "01 n" grants n packets, "02 lo hi" sets their largest size."""
        i = 0
        while i < len(data):
            if data[i] == 1 and i + 1 < len(data):
                self._credits += data[i + 1]
                i += 2
            elif data[i] == 2 and i + 2 < len(data):
                self._packet = max(20, int.from_bytes(data[i + 1 : i + 3], "little"))
                i += 3
            else:
                return
