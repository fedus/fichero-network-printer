import asyncio
import unittest
from unittest.mock import patch

from fichero import printer as printer_module
from fichero.printer import Flow, Lost, Printer, Reply
from fichero.protocol import (
    HEAD_DOTS,
    ROLL_END_ROWS,
    ROW_BYTES,
    Fault,
    Paper,
    PrinterFault,
    Raster,
    fault_frame,
    is_done,
    status_fault,
)


class FakePrinter:
    """Behaves like the 6181 described in fichero-desktop's README: reads commands and images from a byte stream."""

    def __init__(self, packet=200, max_packet=244, window=4):
        self.events = asyncio.Queue()
        self.max_packet = max_packet
        self.packet = packet
        self.log = []
        self.images = []
        self.status = 0
        self.paper = 0
        self.die_after = self.stall_after = float("inf")
        self.fault_when_stalled = None
        self.largest_packet = 0
        self.credits = window
        self.received = 0
        self.buffer = b""
        self.events.put_nowait(Flow(bytes([1, window, 2, packet & 0xFF, packet >> 8])))

    def answer(self, *values):
        self.events.put_nowait(Reply(bytes(values)))

    async def send(self, packet):
        assert self.credits > 0, "Packet sent without a credit"
        assert len(packet) <= min(self.packet, self.max_packet), "Packet too large"
        self.largest_packet = max(self.largest_packet, len(packet))
        self.credits -= 1
        self.received += len(packet)
        if self.received > self.die_after:
            self.events.put_nowait(Lost())
            return
        self.buffer += packet
        while self.parse():
            pass
        if self.received > self.stall_after:
            if self.fault_when_stalled:
                self.events.put_nowait(Reply(self.fault_when_stalled))
                self.fault_when_stalled = None
            return
        self.credits += 1
        self.events.put_nowait(Flow(b"\x01\x01"))

    def take(self, n):
        head, self.buffer = self.buffer[:n], self.buffer[n:]
        return head

    def parse(self):
        b = self.buffer
        if not b:
            return False
        if b[0] == 0:
            self.take(1)
        elif b.startswith(b"\x10\xff\x40"):
            self.take(3)
            self.answer(self.status)
        elif b.startswith(b"\x10\xff\x10\x00") and len(b) >= 5:
            self.log.append(f"density {self.take(5)[4]}")
            self.answer(*b"OK")
        elif b.startswith(b"\x10\xff\x10\x03") and len(b) >= 5:
            self.paper = self.take(5)[4]
            self.log.append(f"paper {self.paper}")
        elif b.startswith(b"\x10\xff\xfe\x01"):
            self.take(4)
            self.log.append("start")
        elif b.startswith(b"\x10\xff\xfe\x45"):
            self.take(4)
            self.log.append("stop")
            self.answer(*((0xFE, 0x02) if self.paper == Paper.SHEET.value else (0xAA,)))
        elif b.startswith(b"\x1d\x0c"):
            self.take(2)
            self.log.append("next")
        elif b.startswith(b"\x1d\x76\x30\x00") and len(b) >= 8:
            size = int.from_bytes(b[4:6], "little") * int.from_bytes(b[6:8], "little")
            if len(b) < 8 + size:
                return False
            self.images.append(self.take(8 + size)[8:])
            self.log.append("image")
        else:
            assert len(b) < 8, f"Unknown command {b[:8].hex()}"
            return False
        return True


def page(rows):
    return Raster(bytes(i * 31 % 251 + 1 for i in range(rows * ROW_BYTES)))


class PrinterTest(unittest.IsolatedAsyncioTestCase):
    async def assert_fault(self, fault, action):
        with self.assertRaises(PrinterFault) as raised:
            await action
        self.assertEqual(fault, raised.exception.fault)

    async def test_sheet_arrives_intact_in_the_right_order(self):
        fake = FakePrinter()
        sent = page(2360)
        printer = Printer(fake)
        self.assertTrue(await printer.print_page(sent, Paper.SHEET, 2))
        self.assertEqual(["density 2", "paper 3", "start", "image", "next", "stop"], fake.log)
        self.assertEqual([sent.bits], fake.images)
        self.assertEqual(len(sent.bits) + 8, printer.transfer.size)
        self.assertGreater(printer.transfer.seconds, 0)
        self.assertGreaterEqual(printer.transfer.packets * printer.transfer.packet_size, printer.transfer.size)
        self.assertLessEqual(printer.transfer.waited, printer.transfer.seconds)

    async def test_roll_uses_its_own_order(self):
        fake = FakePrinter()
        printer = Printer(fake)
        await printer.print_page(page(50), Paper.ROLL, 4)
        transfer = printer.transfer
        await printer.feed_roll_end(page(50), Paper.ROLL, 4)
        self.assertLess(transfer.longest_pause, 0.5)  # only counts the image, not the commands around it
        self.assertEqual(["density 4", "start", "paper 1", "image", "stop"] * 2, fake.log)
        self.assertEqual(bytes(ROLL_END_ROWS * ROW_BYTES), fake.images[1])

    async def test_blank_end_of_the_last_page_counts_as_margin(self):
        fake = FakePrinter()
        printer = Printer(fake)
        await printer.feed_roll_end(Raster(page(50).bits + bytes(6 * ROW_BYTES)), Paper.ROLL, 4)
        self.assertEqual((ROLL_END_ROWS - 6) * ROW_BYTES, len(fake.images[0]))
        await printer.feed_roll_end(Raster(page(50).bits + bytes(ROLL_END_ROWS * ROW_BYTES)), Paper.ROLL, 4)
        await printer.feed_roll_end(Raster(bytes(40 * ROW_BYTES)), Paper.ROLL, 4)
        self.assertEqual(1, len(fake.images))

    async def test_several_pages_in_a_row(self):
        fake = FakePrinter(window=1)
        printer = Printer(fake)
        pages = [page(100 + i) for i in range(3)]
        for each in pages:
            await printer.print_page(each, Paper.SHEET, 2)
        self.assertEqual([each.bits for each in pages], fake.images)

    async def test_packets_fit_the_connection(self):
        fake = FakePrinter(packet=200, max_packet=20)
        await Printer(fake).print_page(page(30), Paper.SHEET, 2)
        self.assertEqual(20, fake.largest_packet)
        self.assertEqual(1, len(fake.images))

    async def test_cancelled_page_is_completed_with_blanks(self):
        fake = FakePrinter()
        checks = iter(range(1000))
        self.assertFalse(await Printer(fake).print_page(page(500), Paper.SHEET, 2, lambda: next(checks) >= 10))
        self.assertEqual(500 * ROW_BYTES, len(fake.images[0]))
        self.assertNotEqual(0, fake.images[0][0])
        self.assertEqual(bytes(1000), fake.images[0][-1000:])
        self.assertEqual("stop", fake.log[-1])

    async def test_job_cancelled_before_it_starts_sends_nothing(self):
        fake = FakePrinter()
        self.assertFalse(await Printer(fake).print_page(page(5), Paper.SHEET, 2, lambda: True))
        self.assertEqual(0, fake.largest_packet)

    async def test_problems_are_reported_before_printing(self):
        for status, fault in ((0x06, Fault.COVER), (0x04, Fault.PAPER), (0x40, Fault.HOT)):
            fake = FakePrinter()
            fake.status = status
            await self.assert_fault(fault, Printer(fake).print_page(page(5), Paper.SHEET, 2))
            self.assertEqual([], fake.log)

    async def test_waits_for_the_user(self):
        for status, fault in ((0x04, Fault.PAPER), (0x40, Fault.HOT)):
            fake = FakePrinter()
            fake.status = status
            printer = Printer(fake)
            printer.paper_wait = 10
            messages = []

            def on_waiting(problem, fake=fake, messages=messages):
                messages.append(problem)
                fake.status = 0

            printer.on_waiting = on_waiting
            self.assertTrue(await printer.print_page(page(5), Paper.SHEET, 2))
            self.assertEqual([fault, None], messages)
            self.assertEqual(1, len(fake.images))

    async def test_waiting_can_be_cancelled_and_ends(self):
        fake = FakePrinter()
        fake.status = 0x04
        printer = Printer(fake)
        printer.paper_wait = 10
        messages = []
        printer.on_waiting = messages.append
        self.assertFalse(await printer.print_page(page(5), Paper.SHEET, 2, lambda: bool(messages)))
        printer.paper_wait = 0.6
        await self.assert_fault(Fault.PAPER, printer.print_page(page(5), Paper.SHEET, 2))
        self.assertEqual([], fake.log)

    async def test_low_battery_and_charging_do_not_prevent_printing(self):
        fake = FakePrinter()
        fake.status = 0x28
        self.assertTrue(await Printer(fake).print_page(page(5), Paper.SHEET, 2))

    async def test_lost_connection_is_reported(self):
        fake = FakePrinter()
        fake.die_after = 20_000
        printer = Printer(fake)
        await self.assert_fault(Fault.LOST, printer.print_page(page(500), Paper.SHEET, 2))
        await self.assert_fault(Fault.LOST, printer.check_ready())

    async def test_running_out_of_paper_mid_page_is_reported(self):
        fake = FakePrinter()
        fake.stall_after = 20_000
        fake.fault_when_stalled = b"\xff\x04"
        with patch.object(printer_module, "FAULT_S", 0.3):
            await self.assert_fault(Fault.PAPER, Printer(fake).print_page(page(500), Paper.SHEET, 2))

    async def test_a_silent_printer_is_reported(self):
        fake = FakePrinter()
        fake.stall_after = 20_000
        with patch.object(printer_module, "DATA_S", 0.3):
            await self.assert_fault(Fault.SILENT, Printer(fake).print_page(page(500), Paper.SHEET, 2))


class ProtocolTest(unittest.TestCase):
    def test_replies_are_recognized(self):
        self.assertTrue(is_done(b"OK\r\n"))
        self.assertTrue(is_done(b"\xaa"))
        self.assertFalse(is_done(b"\x00"))
        self.assertFalse(is_done(b""))
        self.assertIsNone(fault_frame(b"OK"))
        self.assertEqual(Fault.PAPER, fault_frame(b"\xff\x04"))
        self.assertIsNone(status_fault(0x29))

    def test_rows_must_be_complete(self):
        self.assertEqual(HEAD_DOTS, ROW_BYTES * 8)
        with self.assertRaises(ValueError):
            Raster(bytes(ROW_BYTES + 1))
