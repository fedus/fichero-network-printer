"""Finds the printer and connects to it.

It advertises itself over Bluetooth Low Energy, but prints over Bluetooth Classic (a "serial port"). Linux prefers that
for devices that speak both, and would need special settings on the host to use Low Energy fast enough.
"""

import asyncio
import logging
import os
import socket
from contextlib import asynccontextmanager, suppress

from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakDBusError
from dbus_fast import Variant
from dbus_fast.service import ServiceInterface, method

from .bluez import SERVICE, BluetoothProblem, explained
from .message_bus import call, message_bus, our_host_uid
from .printer import Flow, Lost, Reply
from .protocol import Fault, PrinterFault

log = logging.getLogger(__name__)

NAME_PREFIX = "FICHERO_6181"
SERIAL_PORT = "00001101-0000-1000-8000-00805f9b34fb"
PROFILE_PATH = "/fichero/serial_port"
FIND_S = 15
CONNECT_S = 30
CONNECT_ATTEMPTS = 3


async def find() -> BLEDevice:
    """Doesn't need pairing. The printer can't be seen while something else is connected to it."""
    os.environ.setdefault("BLEAK_DBUS_AUTH_UID", str(our_host_uid()))
    async with explained():
        device = await BleakScanner.find_device_by_filter(
            lambda device, seen: (seen.local_name or device.name or "").upper().startswith(NAME_PREFIX), timeout=FIND_S
        )
    if device is None:
        raise BluetoothProblem("No Fichero found. Is it switched on, close enough, and not in use by a phone?")
    return device


class SerialPort(ServiceInterface):
    """BlueZ calls this to hand over an open connection, so that we don't need access to the Bluetooth hardware."""

    def __init__(self) -> None:
        super().__init__("org.bluez.Profile1")
        self.connections: asyncio.Queue[int] = asyncio.Queue()

    @method()
    def NewConnection(self, device: "o", fd: "h", properties: "a{sv}") -> None:  # noqa: F722, F821
        self.connections.put_nowait(fd)

    @method()
    def RequestDisconnection(self, device: "o") -> None:  # noqa: F821
        pass  # the connection ends, which we notice anyway

    @method()
    def Release(self) -> None:
        pass


async def _open_serial_port(bus, path: str) -> socket.socket:
    serial_port = SerialPort()
    bus.export(PROFILE_PATH, serial_port)
    options = {
        "Name": Variant("s", "Fichero"),
        "Role": Variant("s", "client"),
        "RequireAuthentication": Variant("b", False),
        "RequireAuthorization": Variant("b", False),
        "AutoConnect": Variant("b", False),
    }
    await call(
        bus,
        SERVICE,
        "/org/bluez",
        "org.bluez.ProfileManager1",
        "RegisterProfile",
        "osa{sv}",
        PROFILE_PATH,
        SERIAL_PORT,
        options,
    )
    for attempt in range(1, CONNECT_ATTEMPTS + 1):
        try:
            async with asyncio.timeout(CONNECT_S):
                await call(bus, SERVICE, path, "org.bluez.Device1", "ConnectProfile", "s", SERIAL_PORT)
                fd = await serial_port.connections.get()
            connection = socket.socket(fileno=fd)
            connection.setblocking(False)
            return connection
        except (BleakDBusError, TimeoutError) as problem:
            log.warning("Connection attempt %d failed: %s", attempt, problem or "no answer")
            await _hang_up(bus, path)
            if attempt == CONNECT_ATTEMPTS:
                raise BluetoothProblem("Could not connect to the printer") from problem
            await asyncio.sleep(1)


async def _hang_up(bus, path: str) -> None:
    try:
        await call(bus, SERVICE, path, "org.bluez.Device1", "Disconnect")
    except BleakDBusError as problem:
        log.info("Could not disconnect properly: %s", problem)


class SerialLink:
    """Implements printer.Link. Bluetooth does the flow control: a packet is accepted when the connection takes it."""

    max_packet = 1024
    WINDOW = 4

    def __init__(self, connection: socket.socket) -> None:
        self.events: asyncio.Queue[Reply | Flow | Lost] = asyncio.Queue()
        self.events.put_nowait(Flow(self.WINDOW))
        self._connection = connection
        self._outgoing: asyncio.Queue[bytes] = asyncio.Queue()
        self._ended = False
        self._tasks = [asyncio.create_task(self._read()), asyncio.create_task(self._write())]

    async def send(self, packet: bytes) -> None:
        if self._ended:
            raise PrinterFault(Fault.LOST)
        self._outgoing.put_nowait(packet)

    async def _read(self) -> None:
        try:
            while data := await asyncio.get_running_loop().sock_recv(self._connection, 1024):
                log.debug("Received %s", data.hex(" "))
                self.events.put_nowait(Reply(data))
        except OSError as problem:
            log.info("Connection ended: %s", problem)
        self._end()

    async def _write(self) -> None:
        try:
            while True:
                await asyncio.get_running_loop().sock_sendall(self._connection, await self._outgoing.get())
                self.events.put_nowait(Flow(1))
        except OSError as problem:
            log.info("Connection ended: %s", problem)
        self._end()

    def _end(self) -> None:
        self._ended = True
        self.events.put_nowait(Lost())

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        with suppress(OSError):  # already ended
            # BlueZ keeps its own copy of the connection, so closing ours isn't enough.
            self._connection.shutdown(socket.SHUT_RDWR)
        self._connection.close()


@asynccontextmanager
async def connect():
    """The printer takes one connection at a time, so don't keep it longer than needed."""
    device = await find()
    path = device.details["path"]
    async with explained(), message_bus() as bus:
        connection = await _open_serial_port(bus, path)
        log.info("Connected to %s", device.name)
        link = SerialLink(connection)
        try:
            yield link
        finally:
            await link.close()
            await _hang_up(bus, path)
