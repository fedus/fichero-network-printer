"""An A4 page that shows whether the data arrives fast enough, and whether the sizes are right."""

from PIL import Image, ImageChops, ImageDraw, ImageFont

from .protocol import DOTS_PER_MM, HEAD_DOTS, ROWS_PER_MM, SHEET_FOOT_ROWS, Raster

ROWS = round(297 * ROWS_PER_MM) - SHEET_FOOT_ROWS
RULER_MM = 250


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


def draw_page() -> Image.Image:
    page = Image.new("L", (HEAD_DOTS, ROWS), 255)
    draw = ImageDraw.Draw(page)
    draw.fontmode = "1"  # plain black and white letters
    draw.rectangle((0, 0, HEAD_DOTS - 1, ROWS - 1), outline=0, width=3)

    # Ruler along the side
    for i in range(RULER_MM + 1):
        length = 8 if i % 10 == 0 else 5 if i % 5 == 0 else 3
        draw.line((mm(3), row(20 + i), mm(3 + length), row(20 + i)), fill=0, width=2)
        if i % 10 == 0:
            _text(draw, 12, 18.4 + i, str(i // 10), 3)

    _text(draw, 25, 8, "Fichero network printer: test page", 8)
    _text(draw, 25, 21, "1. The black block: no white or repeated stripes. A bit paler at the top is normal.", 4)
    _text(draw, 25, 27, "2. The slanted lines have to be straight, without steps.", 4)
    _text(draw, 25, 33, "3. The ruler on the left: measure from 0 to 25, it should be 250 mm.", 4)
    _text(draw, 25, 39, "4. The frame has to be complete on all four sides.", 4)

    draw.rectangle((mm(25), row(50), mm(195), row(90)), fill=0)

    gradient = Image.linear_gradient("L").rotate(90).resize((mm(170), row(25)))
    page.paste(gradient, (mm(25), row(95)))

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


def test_page() -> Raster:
    return to_raster(draw_page())
