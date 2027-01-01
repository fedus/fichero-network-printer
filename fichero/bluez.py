"""Talks to the Bluetooth service of the host (BlueZ) over its message bus."""

import os
from contextlib import asynccontextmanager
from pathlib import Path

from bleak.exc import BleakBluetoothNotAvailableError, BleakDBusError, BleakError
from dbus_fast import BusType, Message, MessageType
from dbus_fast.aio import MessageBus
from dbus_fast.auth import AuthExternal
from dbus_fast.errors import AuthError

SERVICE = "org.bluez"


class BluetoothProblem(Exception):
    """Printing can't start, with a message that tells the user what to do."""


def host_uid(uid: int, uid_map: str) -> int:
    """The number of a user outside of this container. It differs from the one inside with rootless Docker."""
    for line in uid_map.splitlines():
        inside, outside, count = map(int, line.split())
        if inside <= uid < inside + count:
            return outside + uid - inside
    return uid


def our_host_uid() -> int:
    """The message bus checks who we claim to be, and it runs outside of this container."""
    return host_uid(os.getuid(), Path("/proc/self/uid_map").read_text())


@asynccontextmanager
async def message_bus():
    bus = MessageBus(bus_type=BusType.SYSTEM, auth=AuthExternal(uid=our_host_uid()), negotiate_unix_fd=True)
    try:
        yield await bus.connect()
    finally:
        bus.disconnect()


async def call(bus: MessageBus, path: str, interface: str, member: str, signature: str = "", *body) -> list:
    reply = await bus.call(
        Message(destination=SERVICE, path=path, interface=interface, member=member, signature=signature, body=[*body])
    )
    if reply.message_type == MessageType.ERROR:
        raise BleakDBusError(reply.error_name, reply.body)
    return reply.body


@asynccontextmanager
async def explained():
    """Turns errors of the message bus and of BlueZ into a BluetoothProblem."""
    try:
        yield
    except BleakBluetoothNotAvailableError as problem:
        raise BluetoothProblem(f"Bluetooth is missing or switched off on this machine ({problem})") from problem
    except (ConnectionResetError, EOFError, AuthError) as problem:
        # Happens with users that the host doesn't know, like most of those in rootless containers.
        hint = ". With rootless Docker, set FICHERO_USER=0:0 in .env" if our_host_uid() != os.getuid() else ""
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
