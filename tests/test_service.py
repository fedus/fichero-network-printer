import asyncio
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from fichero import service
from fichero.bluez import BluetoothProblem
from fichero.protocol import ROW_BYTES

from .test_printer import FakePrinter

WIDTH, HEIGHT = 1678, 203


class ServiceTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fake = FakePrinter()
        self.missing = 0  # how often the printer isn't found
        self.connections = 0
        self.announced = []
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "socket"
        for patcher in (patch.object(service, "RETRY_S", 0.01), self.assertLogs(service.log)):
            patcher.__enter__()
            self.addCleanup(patcher.__exit__, None, None, None)
        server = service.Service(self.connect, self.announce)
        self.task = asyncio.create_task(server.run(self.path))
        while not self.path.is_socket():  # noqa: ASYNC110
            await asyncio.sleep(0.01)
        self.reader, self.writer = await asyncio.open_unix_connection(self.path)

    async def asyncTearDown(self):
        self.writer.close()
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    @asynccontextmanager
    async def connect(self):
        if self.missing:
            self.missing -= 1
            raise BluetoothProblem("No Fichero found")
        self.connections += 1
        yield self.fake

    async def announce(self, announcement):
        self.announced.append(announcement)
        try:
            await asyncio.Event().wait()
        finally:
            self.announced.append(None)

    def send(self, *parts):
        for part in parts:
            self.writer.write(part)

    def page(self, gray):
        return b"PAGE %d %d 203 203\n" % (WIDTH, HEIGHT) + bytes([gray]) * (WIDTH * HEIGHT)

    async def answers(self):
        async with asyncio.timeout(20):
            return (await self.reader.read()).decode().splitlines()

    def printed(self):
        """Black or white, for each page."""
        return ["black" if any(image) else "white" for image in self.fake.images if len(image) > 50 * ROW_BYTES]

    async def test_prints_all_pages_over_one_connection(self):
        self.send(b"PRINT roll 2 1\n", self.page(0), self.page(255), self.page(0), b"END\n")
        self.assertEqual(["GO", "DONE"], await self.answers())
        self.assertEqual(["black", "white", "black"], self.printed())
        self.assertEqual(1, self.connections)

    async def test_copies_are_sorted(self):
        self.send(b"PRINT sheet 2 2\n", self.page(0), self.page(255), b"END\n")
        self.assertEqual(["GO", "DONE"], await self.answers())
        self.assertEqual(["black", "white"] * 2, self.printed())

    async def test_waits_until_the_printer_is_there(self):
        self.missing = 2
        self.send(b"PRINT roll 2 1\n", self.page(0), b"END\n")
        self.assertEqual(["WAIT offline", "WAIT offline", "GO", "DONE"], await self.answers())
        self.assertEqual(["black"], self.printed())

    async def test_gives_up_in_the_end(self):
        self.missing = 1000
        with patch.object(service, "PRINTER_WAIT_S", 0):
            self.send(b"PRINT roll 2 1\n", self.page(0), b"END\n")
            self.assertEqual(["FAIL No Fichero found"], await self.answers())

    async def test_says_what_is_missing(self):
        self.fake.status = 4
        self.send(b"PRINT roll 2 1\n", self.page(0), b"END\n")
        self.assertEqual(b"GO\n", await self.reader.readline())
        self.assertEqual(b"WAIT paper\n", await self.reader.readline())
        self.fake.status = 0
        self.assertEqual(["GO", "DONE"], await self.answers())

    async def test_closing_the_connection_cancels(self):
        self.missing = 1000
        self.send(b"PRINT roll 2 1\n", self.page(0), b"END\n")
        await self.reader.readline()
        self.writer.close()
        await asyncio.sleep(0.2)
        self.missing = 0
        self.reader, self.writer = await asyncio.open_unix_connection(self.path)
        self.send(b"PRINT roll 2 1\n", self.page(255), b"END\n")
        self.assertEqual(["GO", "DONE"], await self.answers())
        self.assertEqual(["white"], self.printed())

    async def test_refuses_nonsense(self):
        for start in (b"PRINT paper 2 1\n", b"PRINT roll 9 1\n", b"HELLO\n", b"PRINT roll 2 1\nPAGE 9 99999999 1 1\n"):
            reader, writer = await asyncio.open_unix_connection(self.path)
            writer.write(start)
            async with asyncio.timeout(5):
                self.assertEqual(b"", await reader.read())
            writer.close()
        self.assertEqual(0, self.connections)

    async def test_announcement_lasts_as_long_as_its_connection(self):
        self.send(b"ANNOUNCE 8631\nFichero\nty=Fichero A4\nnote=\nEND\n")
        await asyncio.sleep(0.1)
        [announcement] = self.announced
        self.assertEqual(("Fichero", 8631), (announcement.name, announcement.port))
        self.assertEqual([b"ty=Fichero A4", b"note="], announcement.details)
        self.writer.close()
        await asyncio.sleep(0.1)
        self.assertEqual(None, self.announced[-1])
