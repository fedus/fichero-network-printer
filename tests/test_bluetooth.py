import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bleak.exc import BleakDBusError, BleakError

from fichero import bluetooth
from fichero.printer import Printer
from fichero.protocol import Fault, Paper, PrinterFault, Raster

from .test_printer import FakePrinter, page


class FakeClient:
    """Stands in for the Bluetooth library, with a fake printer behind it."""

    failures = 0
    failure = BleakError("failed")
    broken = False

    def __init__(self, device, disconnected_callback, timeout):
        self.fake = device.fake
        self.disconnected_callback = disconnected_callback
        self.notify = {}
        self.closed = False
        device.client = self
        data = SimpleNamespace(properties=["write-without-response"], max_write_without_response_size=100)
        characteristics = {bluetooth.DATA: data, bluetooth.FLOW: SimpleNamespace()}
        self.services = SimpleNamespace(get_characteristic=characteristics.get)

    async def connect(self):
        if FakeClient.failures:
            FakeClient.failures -= 1
            self.disconnected_callback(self)
            raise FakeClient.failure

    async def start_notify(self, uuid, callback):
        self.notify[uuid] = callback
        self.pass_on()

    def pass_on(self):
        while len(self.notify) == 2 and not self.fake.events.empty():
            event = self.fake.events.get_nowait()
            kind = bluetooth.FLOW if type(event).__name__ == "Flow" else bluetooth.REPLIES
            self.notify[kind](None, bytearray(event.data))

    async def write_gatt_char(self, characteristic, data, response):
        assert not response
        if FakeClient.broken:
            raise BleakError("Not connected")
        await self.fake.send(data)
        self.pass_on()

    async def disconnect(self):
        self.closed = True


class BluetoothTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FakeClient.failures = 0
        FakeClient.failure = BleakError("failed")
        FakeClient.broken = False
        self.prefers_low_energy = True
        self.fake = FakePrinter()
        self.device = SimpleNamespace(name="FICHERO_6181_0000", address="", fake=self.fake)

        async def find(accept, **_):
            seen = SimpleNamespace(local_name=self.device.name)
            return self.device if accept(self.device, seen) else None

        async def prefer_low_energy(_):
            return self.prefers_low_energy

        for name, value in (
            ("BleakClient", FakeClient),
            ("BleakScanner", SimpleNamespace(find_device_by_filter=find)),
            ("_prefer_low_energy", prefer_low_energy),
        ):
            patcher = patch.object(bluetooth, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_prints_after_a_failed_attempt_and_disconnects(self):
        FakeClient.failures = 1
        sent: Raster = page(40)
        with self.assertLogs(bluetooth.log, "WARNING"):
            async with bluetooth.connect() as link:
                await Printer(link).print_page(sent, Paper.SHEET, 2)
        self.assertEqual([sent.bits], self.fake.images)
        self.assertEqual(100, self.fake.largest_packet)
        self.assertTrue(self.device.client.closed)

    async def test_explains_when_the_machine_insists_on_classic(self):
        for failure in (
            BleakDBusError("org.bluez.Error.BREDR.ProfileUnavailable", ["No more profiles to connect to"]),
            BleakDBusError("org.bluez.Error.NotAvailable", ["br-connection-profile-unavailable"]),
        ):
            FakeClient.failures, FakeClient.failure, self.prefers_low_energy = 3, failure, False
            with self.assertRaisesRegex(bluetooth.BluetoothProblem, "Low Energy"):
                async with bluetooth.connect():
                    pass
            self.assertEqual(2, FakeClient.failures)

    async def test_other_devices_are_ignored(self):
        self.device.name = "QL-820NWB"
        with self.assertRaises(bluetooth.BluetoothProblem):
            await bluetooth.find()

    async def test_failed_write_means_the_connection_is_lost(self):
        with self.assertRaises(PrinterFault) as raised:
            async with bluetooth.connect() as link:
                FakeClient.broken = True
                await Printer(link).check_ready()
        self.assertEqual(Fault.LOST, raised.exception.fault)
        self.assertTrue(self.device.client.closed)


class HostUidTest(unittest.TestCase):
    def test_translates_the_user(self):
        self.assertEqual(64610, bluetooth.host_uid(64610, "         0          0 4294967295\n"))
        rootless = "         0       1000          1\n         1     100000      65536\n"
        self.assertEqual(1000, bluetooth.host_uid(0, rootless))
        self.assertEqual(164609, bluetooth.host_uid(64610, rootless))
