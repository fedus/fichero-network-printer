import unittest

from PIL import Image

from fichero.protocol import HEAD_DOTS, ROW_BYTES
from fichero.testpage import ROWS, test_page, to_raster


class TestPageTest(unittest.TestCase):
    def test_black_dots_are_ones_and_images_are_centered(self):
        image = Image.new("L", (2, 1), 255)
        image.putpixel((1, 0), 0)
        bits = to_raster(image).bits
        self.assertEqual(0x80, bits[ROW_BYTES // 2])
        self.assertEqual(1, sum(byte != 0 for byte in bits))

    def test_wide_images_are_cut_on_both_sides(self):
        image = Image.new("L", (HEAD_DOTS + 20, 1), 255)
        image.putpixel((9, 0), 0)
        image.putpixel((10, 0), 0)
        self.assertEqual(bytes([0x80]) + bytes(ROW_BYTES - 1), to_raster(image).bits)

    def test_page_fits_a_sheet(self):
        self.assertEqual(ROWS, test_page().rows)
