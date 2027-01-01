"""Announces the printer in the network, through the service of the host that does this for everybody (Avahi)."""

import asyncio
import logging
from dataclasses import dataclass

from bleak.exc import BleakDBusError

from .message_bus import call, message_bus

log = logging.getLogger(__name__)

SERVICE = "org.freedesktop.Avahi"
GROUP = "org.freedesktop.Avahi.EntryGroup"
TYPE = "_ipp._tcp"
SUBTYPES = ("_universal", "_print")  # phones from Apple look for the first one, IPP Everywhere for the second one

EVERYWHERE = (-1, -1, 0)  # all networks, IPv4 and IPv6, no flags
ESTABLISHED = (1, 2)  # being registered, registered
CHECK_S = 20
RETRY_S = 30


@dataclass
class Announcement:
    name: str
    port: int
    details: list[bytes]  # key=value


async def _register(bus, name: str, announcement: Announcement) -> str:
    [group] = await call(bus, SERVICE, "/", "org.freedesktop.Avahi.Server", "EntryGroupNew")
    service = (*EVERYWHERE, name, TYPE, "")
    await call(
        bus, SERVICE, group, GROUP, "AddService", "iiussssqaay", *service, "", announcement.port, announcement.details
    )
    for subtype in SUBTYPES:
        await call(bus, SERVICE, group, GROUP, "AddServiceSubtype", "iiussss", *service, f"{subtype}._sub.{TYPE}")
    await call(bus, SERVICE, group, GROUP, "Commit")
    return group


async def _keep_registered(announcement: Announcement) -> None:
    async with message_bus() as bus:
        for number in range(1, 10):
            name = announcement.name if number == 1 else f"{announcement.name} ({number})"
            try:
                group = await _register(bus, name, announcement)
                log.info('The printer is called "%s" in the network', name)
                while True:
                    await asyncio.sleep(CHECK_S)
                    [state] = await call(bus, SERVICE, group, GROUP, "GetState")
                    if state not in ESTABLISHED:
                        break
            except BleakDBusError as problem:
                if not problem.dbus_error.endswith("CollisionError"):
                    raise
            log.info('The name "%s" is taken', name)


async def announce(announcement: Announcement) -> None:
    """Runs until it is cancelled, then the printer disappears from the network."""
    while True:
        try:
            await _keep_registered(announcement)
        except BleakDBusError as problem:
            if problem.dbus_error.endswith("ServiceUnknown"):
                log.warning("Nobody can find the printer: this machine needs the service avahi-daemon")
            else:
                log.warning("Could not announce the printer: %s", problem)
        except (OSError, EOFError) as problem:
            log.warning("Could not announce the printer: %s", problem)
        await asyncio.sleep(RETRY_S)
