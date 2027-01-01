"""Pages that show whether the data arrives fast enough, and whether the sizes are right."""

from PIL import Image, ImageChops, ImageDraw, ImageFont

from .protocol import DOTS_PER_MM, HEAD_DOTS, ROWS_PER_MM, SHEET_FOOT_ROWS, Raster

A4_ROWS = round(297 * ROWS_PER_MM) - SHEET_FOOT_ROWS
SHORT_ROWS = round(60 * ROWS_PER_MM)


def mm(value: float) -> int:
    """Sideways, and for the size of letters."""
    return round(value * DOTS_PER_MM)


def row(value: float) -> int:
    """Along the paper."""
    return round(value * ROWS_PER_MM)


def to_raster(image: Image.Image) -> Raster:
    """Centered on the head, like the paper."""
    page = Image.new("1", (HEAD_DOTS, image.height), 255)
    page.paste(image.convert("1"), ((HEAD_DOTS - image.width) // 2, 0))
    return Raster(ImageChops.invert(page).tobytes())


def _text(draw: ImageDraw.ImageDraw, x: float, y: float, text: str, size: float) -> None:
    draw.text((mm(x), row(y)), text, fill=0, font=ImageFont.load_default(mm(size)))


def _blank(rows: int, ruler_from: float, ruler_mm: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    """A page with a frame, and a ruler along the left side."""
    page = Image.new("L", (HEAD_DOTS, rows), 255)
    draw = ImageDraw.Draw(page)
    draw.fontmode = "1"  # plain black and white letters
    draw.rectangle((0, 0, HEAD_DOTS - 1, rows - 1), outline=0, width=3)
    for i in range(ruler_mm + 1):
        length = 8 if i % 10 == 0 else 5 if i % 5 == 0 else 3
        draw.line((mm(3), row(ruler_from + i), mm(3 + length), row(ruler_from + i)), fill=0, width=2)
        if i % 10 == 0:
            _text(draw, 12, ruler_from - 1.6 + i, str(i // 10), 3)
    return page, draw


def _gradient(page: Image.Image, top: float, height: float) -> None:
    gradient = Image.linear_gradient("L").rotate(90).resize((mm(170), row(height)))
    page.paste(gradient, (mm(25), row(top)))


def draw_short_page() -> Image.Image:
    """Shows whether printing works, but not whether the data is fast enough: it fits the printer's memory."""
    page, draw = _blank(SHORT_ROWS, 5, 50)
    _text(draw, 25, 5, "Fichero network printer: short test page", 6)
    _text(draw, 25, 14, "Ruler from 0 to 5: 50 mm. Black block: 170 mm wide. The frame is complete.", 4)
    draw.rectangle((mm(25), row(22), mm(195), row(34)), fill=0)
    _gradient(page, 38, 10)
    _text(draw, 25, 51, "The quick brown fox jumps over the lazy dog 0123456789 (3 mm)", 3)
    return page


def draw_a4_page() -> Image.Image:
    page, draw = _blank(A4_ROWS, 20, 250)
    _text(draw, 25, 8, "Fichero network printer: test page", 8)
    _text(draw, 25, 21, "1. The black block: no white or repeated stripes. A bit paler at the top is normal.", 4)
    _text(draw, 25, 27, "2. The slanted lines have to be straight, without steps.", 4)
    _text(draw, 25, 33, "3. The ruler on the left: measure from 0 to 25, it should be 250 mm.", 4)
    _text(draw, 25, 39, "4. The frame has to be complete on all four sides.", 4)

    draw.rectangle((mm(25), row(50), mm(195), row(90)), fill=0)

    _gradient(page, 95, 25)

    # Fine lines, 1 to 6 dots
    x = mm(25)
    for dots in (1, 2, 3, 4, 6):
        for _ in range(mm(30) // (2 * dots)):
            draw.rectangle((x, row(125), x + dots - 1, row(145)), fill=0)
            x += 2 * dots
        x += mm(5) - x % 8

    for i in range(5):
        draw.line((mm(25 + i * 25), row(152), mm(95 + i * 25), row(262)), fill=0, width=3)

    sizes = ((265, 2.5), (269, 3), (274, 4), (281, 6))
    for y, size in sizes:
        _text(draw, 25, y, f"The quick brown fox jumps over the lazy dog 0123456789 ({size} mm)", size)
    return page


def short_page() -> Raster:
    return to_raster(draw_short_page())


def a4_page() -> Raster:
    return to_raster(draw_a4_page())
