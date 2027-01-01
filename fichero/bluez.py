"""What can go wrong with the Bluetooth service of the host (BlueZ)."""

import os
from contextlib import asynccontextmanager

from bleak.exc import BleakBluetoothNotAvailableError, BleakDBusError, BleakError
from dbus_fast.errors import AuthError

from .message_bus import our_host_uid

SERVICE = "org.bluez"


class BluetoothProblem(Exception):
    """Printing can't start, with a message that tells the user what to do."""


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
