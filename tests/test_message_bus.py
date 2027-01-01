import unittest

from fichero.message_bus import host_uid


class HostUidTest(unittest.TestCase):
    def test_translates_the_user(self):
        self.assertEqual(64610, host_uid(64610, "         0          0 4294967295\n"))
        rootless = "         0       1000          1\n         1     100000      65536\n"
        self.assertEqual(1000, host_uid(0, rootless))
        self.assertEqual(164609, host_uid(64610, rootless))
