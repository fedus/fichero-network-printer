"""Turns a page of grays into the dots of the printer."""

from PIL import Image, ImageChops, ImageFilter

from .protocol import DOTS_PER_MM, HEAD_DOTS, ROWS_PER_MM, SHEET_FOOT_ROWS, Paper, Raster

MM_PER_INCH = 25.4
NATIVE_DPI = 203

DARK = 70
LIGHT = 185


def to_raster(image: Image.Image) -> Raster:
    """Centered on the head, like the paper."""
    page = Image.new("1", (HEAD_DOTS, image.height), 255)
    page.paste(image.convert("1"), ((HEAD_DOTS - image.width) // 2, 0))
    return Raster(ImageChops.invert(page).tobytes())


def _sharpen_edges(image: Image.Image) -> Image.Image:
    """Makes the edges of text and barcodes plain black and white. Dithering would turn their grays into ragged dots."""
    dark_nearby = image.filter(ImageFilter.MinFilter(5)).point(lambda value: 255 * (value < DARK))
    light_nearby = image.filter(ImageFilter.MaxFilter(5)).point(lambda value: 255 * (value > LIGHT))
    return Image.composite(
        image.point(lambda value: 255 * (value >= 128)), image, ImageChops.multiply(dark_nearby, light_nearby)
    )


def render(image: Image.Image, x_dpi: int, y_dpi: int, paper: Paper) -> Raster:
    """Takes a page in gray ("L"), and corrects its length for how far the printer really moves the paper."""
    height = max(1, round(image.height / y_dpi * MM_PER_INCH * ROWS_PER_MM))
    if x_dpi == NATIVE_DPI:
        # Repeating a row now and then keeps the dots as they are, smoothing would blur them.
        image = image.resize((image.width, height), Image.Resampling.NEAREST)
    else:
        width = max(1, round(image.width / x_dpi * MM_PER_INCH * DOTS_PER_MM))
        image = image.resize((width, height), Image.Resampling.LANCZOS)
    if paper == Paper.SHEET:
        image = image.crop((0, 0, image.width, max(1, height - SHEET_FOOT_ROWS)))
    if paper == Paper.TATTOO:
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return to_raster(_sharpen_edges(image))
