"""The print service, and commands to try the connection to the printer."""

import argparse
import asyncio
import logging
import signal
import sys
from pathlib import Path

from . import bluetooth, testpage
from .printer import Printer
from .protocol import MAX_DENSITY, Paper, PrinterFault
from .service import Service

PAPER_WAIT_S = 120
NEEDED_KB_PER_S = 16  # about 80 rows per second


async def serve(path: Path) -> None:
    # Ends the connection to the printer properly when the container is stopped.
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    await Service().run(path)


async def find() -> None:
    device = await bluetooth.find()
    print(f"Found {device.name} ({device.address})")


async def status() -> None:
    async with bluetooth.connect() as link:
        await Printer(link).check_ready()
    print("The printer is ready")


async def test(size: str, paper: Paper, density: int) -> None:
    page = testpage.a4_page() if size == "a4" else testpage.short_page()
    print("Searching for the printer...")
    async with bluetooth.connect() as link:
        printer = Printer(link)
        printer.paper_wait = PAPER_WAIT_S
        printer.on_waiting = lambda fault: print(f"{fault.value}. Waiting..." if fault else "Going on")
        print("Printing...")
        await printer.print_page(page, paper, density)
        transfer = printer.transfer
        if paper != Paper.SHEET:
            await printer.feed_roll_end(page, paper, density)
    if size != "a4":
        print("Done")
        return
    print("Done. Please pass on these numbers, and how the page looks:")
    kilobytes = transfer.size / 1000
    speed = kilobytes / transfer.seconds
    print(f"  {kilobytes:.0f} KB in {transfer.seconds:.1f} s = {speed:.1f} KB/s")
    print(
        f"  waited {transfer.waited:.1f} s for the printer to accept more, longest pause {transfer.longest_pause:.2f} s"
    )
    if speed < NEEDED_KB_PER_S:
        print(f"  The printer needs about {NEEDED_KB_PER_S} KB/s, slower data leaves white lines")


def main() -> int:
    parser = argparse.ArgumentParser(prog="fichero", description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true", help="show what happens in detail")
    commands = parser.add_subparsers(dest="command", required=True)
    serve_parser = commands.add_parser("serve", help="print what arrives through a socket")
    serve_parser.add_argument("socket", type=Path)
    commands.add_parser("find", help="search for the printer")
    commands.add_parser("status", help="connect, and tell whether it can print")
    test_parser = commands.add_parser("test", help="print a test page")
    test_parser.add_argument("--size", choices=["short", "a4"], default="short", help="only a4 shows the speed")
    test_parser.add_argument("--paper", choices=[paper.name.lower() for paper in Paper], default="sheet")
    test_parser.add_argument("--darkness", type=int, choices=range(MAX_DENSITY + 1), default=2)
    options = parser.parse_args()
    chatty = options.verbose or options.command == "serve"
    logging.basicConfig(level=logging.INFO if chatty else logging.WARNING, format="%(message)s")
    if not options.verbose:
        logging.getLogger("bleak").setLevel(logging.ERROR)
    commands_to_run = {
        "serve": lambda: serve(options.socket),
        "find": find,
        "status": status,
        "test": lambda: test(options.size, Paper[options.paper.upper()], options.darkness),
    }
    try:
        asyncio.run(commands_to_run[options.command]())
    except (bluetooth.BluetoothProblem, PrinterFault) as problem:
        print(problem, file=sys.stderr)
        return 1
    except (KeyboardInterrupt, asyncio.CancelledError):
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
