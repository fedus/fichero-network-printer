import unittest

from fichero.testpage import A4_ROWS, SHORT_ROWS, a4_page, short_page


class TestPageTest(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(A4_ROWS, a4_page().rows)
        self.assertEqual(SHORT_ROWS, short_page().rows)
