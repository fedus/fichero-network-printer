"""Commands of the Fichero A4 (model 6181). Knows nothing about Bluetooth or images.

Based on https://github.com/Dilaaw/fichero-desktop (src/printer.rs), see THIRD_PARTY_NOTICES.md.
"""

from enum import Enum

HEAD_DOTS = 1648
ROW_BYTES = HEAD_DOTS // 8
DOTS_PER_MM = 8

# The paper moves a bit less than 1/8 mm per row: 25 cm of 8 rows per mm came out 24.6 cm long.
ROWS_PER_MM = 8 * 250 / 246

# Rows left blank at the bottom of a sheet: printing there would spill onto the next one.
SHEET_FOOT_ROWS = 16

# Blank rows after the last page on a roll, so that the paper isn't torn right at the last line.
ROLL_END_ROWS = 16

MAX_DENSITY = 4


class Paper(Enum):
    ROLL = 1
    SHEET = 3
    TATTOO = 4


class Fault(Enum):
    COVER = "The printer cover is open"
    PAPER = "The printer is out of paper"
    HOT = "The printer is too hot, let it cool down"
    LOST = "The Bluetooth connection to the printer was lost"
    SILENT = "The printer stopped answering, switch it off and on again"


class PrinterFault(Exception):
    def __init__(self, fault: Fault):
        super().__init__(fault.value)
        self.fault = fault


class Raster:
    """A page of packed rows: 1 bit per dot, leftmost dot in the highest bit, 1 = black."""

    def __init__(self, bits: bytes):
        if len(bits) % ROW_BYTES:
            raise ValueError("Incomplete row")
        self.bits = bits
        self.rows = len(bits) // ROW_BYTES

    @property
    def blank_rows_at_end(self) -> int:
        return (len(self.bits) - len(self.bits.rstrip(b"\0"))) // ROW_BYTES


STATUS = bytes([0x10, 0xFF, 0x40])
WAKE = bytes(12)
START = bytes([0x10, 0xFF, 0xFE, 0x01])
STOP = bytes([0x10, 0xFF, 0xFE, 0x45])
NEXT_SHEET = bytes([0x1D, 0x0C])
IMAGE_HEADER_BYTES = 8


def density_command(level: int) -> bytes:
    return bytes([0x10, 0xFF, 0x10, 0x00, min(max(level, 0), MAX_DENSITY)])


def paper_command(paper: Paper) -> bytes:
    return bytes([0x10, 0xFF, 0x10, 0x03, paper.value])


def image_command(raster: Raster) -> bytes:
    if not 1 <= raster.rows <= 0xFFFF:
        raise ValueError("Page too long")
    size = ROW_BYTES.to_bytes(2, "little") + raster.rows.to_bytes(2, "little")
    return bytes([0x1D, 0x76, 0x30, 0x00]) + size + raster.bits


STATUS_BUSY = 0x01


def status_fault(status: int) -> Fault | None:
    """Low battery (0x08) is ignored: black areas make the voltage dip, and the flag comes on for no reason."""
    if status & 0x02:
        return Fault.COVER
    if status & 0x04:
        return Fault.PAPER
    if status & 0x50:
        return Fault.HOT
    return None


def fault_frame(reply: bytes) -> Fault | None:
    """Errors that the printer reports by itself, as FF nn."""
    if len(reply) != 2 or reply[0] != 0xFF:
        return None
    if reply[1] & 0x02:
        return Fault.COVER
    if reply[1] & 0x04:
        return Fault.PAPER
    if reply[1] & 0x01:
        return Fault.HOT
    return None


def is_done(reply: bytes) -> bool:
    return reply.startswith((b"\xaa", b"OK"))
