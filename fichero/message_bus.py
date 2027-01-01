"""The message bus (D-Bus) of the host, our only way to its services."""

import os
from contextlib import asynccontextmanager
from pathlib import Path

from bleak.exc import BleakDBusError
from dbus_fast import BusType, Message, MessageType
from dbus_fast.aio import MessageBus
from dbus_fast.auth import AuthExternal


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


async def call(
    bus: MessageBus, service: str, path: str, interface: str, member: str, signature: str = "", *body
) -> list:
    reply = await bus.call(
        Message(destination=service, path=path, interface=interface, member=member, signature=signature, body=[*body])
    )
    if reply.message_type == MessageType.ERROR:
        raise BleakDBusError(reply.error_name, reply.body)
    return reply.body
