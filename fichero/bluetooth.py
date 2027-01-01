"""Finds the printer and connects to it, through the Bluetooth service of the host (BlueZ)."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakBluetoothNotAvailableError, BleakDBusError, BleakError
from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.auth import AuthExternal
from dbus_fast.errors import AuthError

from .printer import Flow, Lost, Reply
from .protocol import Fault, PrinterFault

log = logging.getLogger(__name__)

NAME_PREFIX = "FICHERO_6181"
FIND_S = 15
CONNECT_S = 15
CONNECT_ATTEMPTS = 3
STEP_S = 5
SMALLEST_PACKET = 20


def _uuid(short: str) -> str:
    return f"0000{short}-0000-1000-8000-00805f9b34fb"


REPLIES = _uuid("ff01")
DATA = _uuid("ff02")
FLOW = _uuid("ff03")


def host_uid(uid: int, uid_map: str) -> int:
    """The number of a user outside of this container. It differs from the one inside with rootless Docker."""
    for line in uid_map.splitlines():
        inside, outside, count = map(int, line.split())
        if inside <= uid < inside + count:
            return outside + uid - inside
    return uid


def _our_host_uid() -> int:
    return host_uid(os.getuid(), Path("/proc/self/uid_map").read_text())


def _introduce_ourselves() -> None:
    """The message bus checks who we claim to be, and it runs outside of this container."""
    os.environ.setdefault("BLEAK_DBUS_AUTH_UID", str(_our_host_uid()))


class BluetoothProblem(Exception):
    """Printing can't start, with a message that tells the user what to do."""


@asynccontextmanager
async def _explain():
    try:
        yield
    except BleakBluetoothNotAvailableError as problem:
        raise BluetoothProblem(f"Bluetooth is missing or switched off on this machine ({problem})") from problem
    except (ConnectionResetError, EOFError, AuthError) as problem:
        # Happens with users that the host doesn't know, like most of those in rootless containers.
        hint = ". With rootless Docker, set FICHERO_USER=0:0 in .env" if _our_host_uid() != os.getuid() else ""
        raise BluetoothProblem(
            f"The message bus of this machine doesn't accept the user of this container{hint} ({problem})"
        ) from problem
    except (FileNotFoundError, PermissionError, ConnectionRefusedError) as problem:
        raise BluetoothProblem(
            f"Can't talk to the Bluetooth service of this machine, is it running and is /run/dbus mounted? ({problem})"
        ) from problem
    except BleakDBusError as problem:
        if problem.dbus_error.endswith("ServiceUnknown"):
            raise BluetoothProblem("The Bluetooth service (BlueZ) of this machine isn't running") from problem
        if problem.dbus_error.endswith("AccessDenied"):
            raise BluetoothProblem(f"This machine doesn't let the container use Bluetooth ({problem})") from problem
        raise BluetoothProblem(f"Bluetooth problem: {problem}") from problem
    except BleakError as problem:
        raise BluetoothProblem(f"Bluetooth problem: {problem}") from problem


async def _prefer_low_energy(device: BLEDevice) -> bool:
    """
    The printer also speaks Bluetooth Classic, and then BlueZ doesn't use Low Energy unless told to.
    It can only be told since version 5.80, and with its experimental features switched on.
    """
    bus = await MessageBus(bus_type=BusType.SYSTEM, auth=AuthExternal(uid=_our_host_uid())).connect()
    try:
        reply = await bus.call(
            Message(
                destination="org.bluez",
                path=device.details["path"],
                interface="org.freedesktop.DBus.Properties",
                member="Set",
                signature="ssv",
                body=["org.bluez.Device1", "PreferredBearer", Variant("s", "le")],
            )
        )
    finally:
        bus.disconnect()
    if reply.message_type == MessageType.ERROR:
        log.info("Could not choose Bluetooth Low Energy: %s", reply.body)
        return False
    return True


def _used_classic(problem: Exception) -> bool:
    return isinstance(problem, BleakDBusError) and (
        ".BREDR." in problem.dbus_error or "br-connection" in (problem.dbus_error_details or "")
    )


async def find() -> BLEDevice:
    """Doesn't need pairing. The printer can't be seen while something else is connected to it."""
    _introduce_ourselves()
    async with _explain():
        device = await BleakScanner.find_device_by_filter(
            lambda device, seen: (seen.local_name or device.name or "").upper().startswith(NAME_PREFIX), timeout=FIND_S
        )
    if device is None:
        raise BluetoothProblem("No Fichero found. Is it switched on, close enough, and not in use by a phone?")
    return device


class BluetoothLink:
    """Implements printer.Link."""

    def __init__(self) -> None:
        self.events: asyncio.Queue[Reply | Flow | Lost] = asyncio.Queue()
        self.max_packet = SMALLEST_PACKET
        self._client: BleakClient | None = None

    async def open(self, device: BLEDevice) -> None:
        client = BleakClient(device, disconnected_callback=lambda _: self.events.put_nowait(Lost()), timeout=CONNECT_S)
        prefers_low_energy = await _prefer_low_energy(device)
        for attempt in range(1, CONNECT_ATTEMPTS + 1):
            try:
                await client.connect()
                break
            except (BleakError, TimeoutError) as problem:
                if _used_classic(problem) and not prefers_low_energy:
                    raise BluetoothProblem(
                        "This machine uses Bluetooth Classic for the printer, but it needs Low Energy. "
                        'See "Once on the host" in README.md'
                    ) from problem
                log.warning("Connection attempt %d failed: %s", attempt, problem or "no answer")
                if attempt == CONNECT_ATTEMPTS:
                    raise BluetoothProblem("Could not connect to the printer") from problem
                await asyncio.sleep(1)
        self._client = client
        # Failed attempts also end up here.
        while not self.events.empty():
            self.events.get_nowait()
        data = client.services.get_characteristic(DATA)
        if data is None or not client.services.get_characteristic(FLOW):
            raise BluetoothProblem("This is not a Fichero A4 printer")
        # The size is agreed on right after connecting. It takes a moment until it is known here.
        for _ in range(20):
            if data.max_write_without_response_size > SMALLEST_PACKET:
                break
            await asyncio.sleep(0.1)
        self.max_packet = data.max_write_without_response_size
        self._data = data
        self._confirm = "write-without-response" not in data.properties
        await client.start_notify(REPLIES, lambda _, value: self.events.put_nowait(Reply(bytes(value))))
        await client.start_notify(FLOW, lambda _, value: self.events.put_nowait(Flow(bytes(value))))
        log.info("Connected to %s, up to %d bytes per packet", device.name, self.max_packet)

    async def send(self, packet: bytes) -> None:
        try:
            async with asyncio.timeout(STEP_S):
                await self._client.write_gatt_char(self._data, packet, response=self._confirm)
        except (BleakError, TimeoutError) as problem:
            raise PrinterFault(Fault.LOST) from problem

    async def close(self) -> None:
        if self._client:
            try:
                await self._client.disconnect()
            except (BleakError, TimeoutError) as problem:
                log.warning("Could not disconnect properly: %s", problem)


@asynccontextmanager
async def connect():
    """The printer takes one connection at a time, so don't keep it longer than needed."""
    device = await find()
    link = BluetoothLink()
    try:
        async with _explain():
            await link.open(device)
        yield link
    finally:
        await link.close()
