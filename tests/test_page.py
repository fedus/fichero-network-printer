import unittest

from PIL import Image, ImageDraw

from fichero.page import render, to_raster
from fichero.protocol import HEAD_DOTS, ROW_BYTES, ROWS_PER_MM, SHEET_FOOT_ROWS, Paper


def black(raster) -> int:
    return sum(byte.bit_count() for byte in raster.bits)


class ToRasterTest(unittest.TestCase):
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


class RenderTest(unittest.TestCase):
    def test_length_is_corrected_for_any_resolution(self):
        for dpi in (203, 300, 600):
            a4 = Image.new("L", (round(210 / 25.4 * dpi), round(297 / 25.4 * dpi)), 255)
            self.assertAlmostEqual(297 * ROWS_PER_MM, render(a4, dpi, dpi, Paper.ROLL).rows, delta=3)
            self.assertAlmostEqual(297 * ROWS_PER_MM - SHEET_FOOT_ROWS, render(a4, dpi, dpi, Paper.SHEET).rows, delta=3)

    def test_width_is_right_for_any_resolution(self):
        for dpi in (203, 300, 600):
            page = Image.new("L", (round(8 * dpi), dpi), 255)
            ImageDraw.Draw(page).rectangle((dpi * 2, 0, dpi * 6 - 1, dpi), fill=0)
            row = render(page, dpi, dpi, Paper.ROLL).bits[50 * ROW_BYTES : 51 * ROW_BYTES]
            self.assertAlmostEqual(4 * 25.4 * 8, sum(byte.bit_count() for byte in row), delta=2)
            self.assertAlmostEqual(
                HEAD_DOTS / 2 - 2 * 25.4 * 8, len(row) * 8 - int.from_bytes(row).bit_length(), delta=2
            )

    def test_smooth_edges_become_plain(self):
        page = Image.new("L", (400, 203), 255)
        draw = ImageDraw.Draw(page)
        draw.rectangle((100, 0, 199, 203), fill=0)
        draw.line((99, 0, 99, 203), fill=150)
        draw.line((200, 0, 200, 203), fill=100)
        rows = {render(page, 203, 203, Paper.ROLL).bits[i * ROW_BYTES : (i + 1) * ROW_BYTES] for i in range(5, 190)}
        self.assertEqual(1, len(rows))

    def test_gray_is_dithered(self):
        page = Image.new("L", (HEAD_DOTS, 203), 128)
        raster = render(page, 203, 203, Paper.ROLL)
        self.assertAlmostEqual(0.5, black(raster) / len(raster.bits) / 8, delta=0.02)

    def test_tattoos_are_mirrored(self):
        page = Image.new("L", (HEAD_DOTS, 20), 255)
        ImageDraw.Draw(page).rectangle((0, 0, 7, 20), fill=0)
        self.assertEqual(0xFF, render(page, 203, 203, Paper.ROLL).bits[0])
        self.assertEqual(0xFF, render(page, 203, 203, Paper.TATTOO).bits[ROW_BYTES - 1])
