"""Prints what the network container sends through a socket that only the two containers share.

A connection is either a print job or an announcement. Both consist of lines, with the pixels of pages in between:

    PRINT paper darkness copies     (roll, sheet or tattoo; 0 to 4)
    PAGE width height x_dpi y_dpi   followed by width * height bytes, 0 is black
    END

    ANNOUNCE port
    name
    key=value                       (any number of these)
    END

A job is answered with any number of "WAIT reason" and "GO", and in the end with "DONE" or "FAIL message". Closing the
connection cancels it. An announcement lasts as long as its connection.
"""

import asyncio
import logging
import os
import time
from contextlib import suppress
from pathlib import Path

from PIL import Image

from . import avahi, bluetooth, page
from .bluez import BluetoothProblem
from .printer import Printer
from .protocol import MAX_DENSITY, Fault, Paper, PrinterFault, Raster

log = logging.getLogger(__name__)

PRINTER_WAIT_S = 15 * 60
PAPER_WAIT_S = 15 * 60
RETRY_S = 5
MAX_WAITING_PAGES = 20
MAX_SIDE = 20_000
MAX_PIXELS = 60_000_000
MAX_COPIES = 99

REASONS = {Fault.COVER: "cover", Fault.PAPER: "paper", Fault.HOT: "hot"}


class Service:
    def __init__(self, connect=bluetooth.connect, announce=avahi.announce):
        self._connect = connect
        self._announce = announce
        self._one_at_a_time = asyncio.Lock()

    async def run(self, path: Path) -> None:
        path.unlink(missing_ok=True)  # noqa: ASYNC240
        server = await asyncio.start_unix_server(self.handle, path)
        # The other container runs as another user. Nobody else can see this folder.
        os.chmod(path, 0o666)  # noqa: PTH101
        log.info("Waiting for print jobs")
        async with server:
            await server.serve_forever()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            match (await reader.readline()).split():
                case [b"PRINT", paper, darkness, copies]:
                    job = Job(reader, writer, Paper[paper.decode().upper()], int(darkness), int(copies))
                    await job.run(self._connect, self._one_at_a_time)
                case [b"ANNOUNCE", port]:
                    await self._handle_announcement(reader, int(port))
        except (ValueError, KeyError, EOFError, ConnectionError) as problem:
            log.warning("Connection ended: %s", problem or type(problem).__name__)
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()

    async def _handle_announcement(self, reader: asyncio.StreamReader, port: int) -> None:
        lines = []
        while (line := await reader.readuntil(b"\n")) != b"END\n":
            lines.append(line.rstrip(b"\n"))
        name, *details = lines
        task = asyncio.create_task(self._announce(avahi.Announcement(name.decode(), port, details)))
        try:
            await reader.read(1)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


class Job:
    def __init__(self, reader, writer, paper: Paper, density: int, copies: int):
        if not (0 <= density <= MAX_DENSITY and 1 <= copies <= MAX_COPIES):
            raise ValueError("Bad options")
        self._reader = reader
        self._writer = writer
        self._paper = paper
        self._density = density
        self._copies = copies
        self._cancelled = False
        self._pages: asyncio.Queue[Raster | None] = asyncio.Queue(MAX_WAITING_PAGES)

    async def run(self, connect, one_at_a_time: asyncio.Lock) -> None:
        receiving = asyncio.create_task(self._receive())
        try:
            async with one_at_a_time:
                await self._print(connect)
            if self._cancelled:
                log.info("The job was cancelled")
            else:
                self._tell("DONE")
        except (BluetoothProblem, PrinterFault) as problem:
            log.warning("The job failed: %s", problem)
            self._tell(f"FAIL {problem}")
        except ValueError as problem:
            log.warning("The job failed: %s", problem)
            self._tell("FAIL Unusable page")
        finally:
            receiving.cancel()
            await asyncio.gather(receiving, return_exceptions=True)

    def _tell(self, line: str) -> None:
        if not self._writer.is_closing():
            self._writer.write(line.replace("\n", " ").encode() + b"\n")

    async def _receive(self) -> None:
        """Takes in pages while others are still printing, so that the sender doesn't have to wait."""
        try:
            while (line := await self._reader.readuntil(b"\n")) != b"END\n":
                match line.split():
                    case [b"PAGE", *numbers]:
                        width, height, x_dpi, y_dpi = map(int, numbers)
                    case _:
                        raise ValueError("Unknown command")
                if not (0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE and width * height <= MAX_PIXELS):
                    raise ValueError("Bad page size")
                if not (72 <= x_dpi <= 1200 and 72 <= y_dpi <= 1200):
                    raise ValueError("Bad resolution")
                pixels = await self._reader.readexactly(width * height)
                image = Image.frombytes("L", (width, height), pixels)
                await self._pages.put(await asyncio.to_thread(page.render, image, x_dpi, y_dpi, self._paper))
            await self._pages.put(None)
            await self._reader.read(1)  # nothing more comes, until the connection is closed
        except (EOFError, ConnectionError, ValueError) as problem:
            log.info("The job ended early: %s", problem or type(problem).__name__)
        self._cancelled = True
        if self._pages.empty():
            self._pages.put_nowait(None)

    async def _print(self, connect) -> None:
        next_page = await self._pages.get()
        end = time.monotonic() + PRINTER_WAIT_S
        connected = False
        while next_page and not self._cancelled:
            try:
                async with connect() as link:
                    connected = True
                    self._tell("GO")
                    await self._print_pages(Printer(link), next_page)
                return
            except BluetoothProblem as problem:
                if connected or time.monotonic() > end:
                    raise
                # It is probably switched off, or a phone uses it.
                log.info("%s", problem)
                self._tell("WAIT offline")
                await asyncio.sleep(RETRY_S)

    async def _all_pages(self, first_page: Raster):
        pages = []
        next_page: Raster | None = first_page
        while next_page:
            yield next_page
            if self._copies > 1:
                pages.append(next_page)
            next_page = await self._pages.get()
        for _ in range(self._copies - 1):
            for copy in pages:
                yield copy

    async def _print_pages(self, printer: Printer, first_page: Raster) -> None:
        printer.paper_wait = PAPER_WAIT_S
        printer.on_waiting = lambda fault: self._tell(f"WAIT {REASONS[fault]}" if fault else "GO")
        last_page = first_page
        async for next_page in self._all_pages(first_page):
            if not await printer.print_page(next_page, self._paper, self._density, lambda: self._cancelled):
                return
            log.info("Printed a page at %.0f KB/s", printer.transfer.size / 1000 / printer.transfer.seconds)
            last_page = next_page
        if self._paper != Paper.SHEET and not self._cancelled:
            printer.paper_wait = 0
            try:
                await printer.feed_roll_end(last_page, self._paper, self._density)
            except PrinterFault as problem:
                # All pages are printed, a missing margin is no reason to call the job failed.
                log.info("No margin after the last page: %s", problem)
