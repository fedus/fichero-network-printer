import asyncio
import socket
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fichero import bluetooth
from fichero.bluez import BluetoothProblem
from fichero.printer import Printer, Reply
from fichero.protocol import Fault, Paper, PrinterFault

from .test_printer import FakePrinter, page


class FindTest(unittest.IsolatedAsyncioTestCase):
    async def find(self, name):
        async def search(accept, **_):
            device = SimpleNamespace(name=name)
            return device if accept(device, SimpleNamespace(local_name=None)) else None

        with patch.object(bluetooth, "BleakScanner", SimpleNamespace(find_device_by_filter=search)):
            return await bluetooth.find()

    async def test_finds_the_printer(self):
        self.assertEqual("FICHERO_6181_BLE", (await self.find("FICHERO_6181_BLE")).name)

    async def test_ignores_other_devices(self):
        for name in ("QL-820NWB", None):
            with self.assertRaises(BluetoothProblem):
                await self.find(name)


class SerialLinkTest(unittest.IsolatedAsyncioTestCase):
    """Connects the link to a fake printer on the other end of a pair of sockets."""

    async def asyncSetUp(self):
        ours, self.theirs = socket.socketpair()
        for end in (ours, self.theirs):
            end.setblocking(False)
        self.link = bluetooth.SerialLink(ours)
        self.fake = FakePrinter()
        self.task = asyncio.create_task(self.run_fake())

    async def asyncTearDown(self):
        self.task.cancel()
        await self.link.close()
        self.theirs.close()

    async def run_fake(self):
        loop = asyncio.get_running_loop()
        while data := await loop.sock_recv(self.theirs, self.fake.max_packet):
            await self.fake.send(data)
            while not self.fake.events.empty():
                event = self.fake.events.get_nowait()
                if isinstance(event, Reply):
                    await loop.sock_sendall(self.theirs, event.data)

    async def test_page_arrives_intact(self):
        sent = page(600)
        self.assertTrue(await Printer(self.link).print_page(sent, Paper.ROLL, 2))
        self.assertEqual([sent.bits], self.fake.images)

    async def test_notices_when_the_printer_is_gone(self):
        printer = Printer(self.link)
        await printer.check_ready()
        self.task.cancel()
        self.theirs.close()
        with self.assertRaises(PrinterFault) as raised:
            await printer.print_page(page(600), Paper.ROLL, 2)
        self.assertEqual(Fault.LOST, raised.exception.fault)

    async def test_close_ends_the_connection_for_everybody(self):
        copy = self.link._connection.dup()  # BlueZ has one too
        self.task.cancel()
        await self.link.close()
        self.assertEqual(b"", await asyncio.wait_for(asyncio.get_running_loop().sock_recv(self.theirs, 1), 2))
        copy.close()
