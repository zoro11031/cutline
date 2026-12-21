"""Portable raster artwork for Design projects."""

import base64
import struct
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO

from .geometry import MM_PER_INCH

FORMATS = ("PNG", "JPEG", "WEBP", "BMP", "TIFF", "GIF")
# Studio's Place image formats, less WMF, which Pillow reads only on Windows.
SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif")
FORMAT_NAMES = "PNG, JPEG, WebP, BMP, TIFF, or GIF"


def file_patterns():
    """Both spellings of each suffix, for file dialogs that match case."""
    return tuple(pattern for suffix in SUFFIXES for pattern in (f"*{suffix}", f"*{suffix.upper()}"))
MAX_PIXELS = 24_000_000
MAX_EDGE = 3200
# Tracing and the Trace preview work at this edge, in pixels.
WORKING_EDGE = 1000
MAX_ENCODED_BYTES = 56_000_000
ORIENTATION_TAG = 0x0112
# Read whole before decoding: Pillow asks the file for as many bytes as a damaged
# header claims, and a file object other than BytesIO allocates all of them.
MAX_FILE_BYTES = 256 * 1024 * 1024
SOURCES = ("Automatic", "Transparency", "Dark artwork", "Light artwork")


def pillow():
    try:
        from PIL import Image
    except ImportError as error:
        raise ValueError("Install Pillow to use sticker artwork.") from error
    return Image


def decode_errors():
    """What Pillow raises for a damaged or hostile image file, beyond OSError."""
    Image = pillow()
    return (OSError, SyntaxError, EOFError, ValueError, TypeError, IndexError, KeyError,
            ZeroDivisionError, struct.error, Image.DecompressionBombError)


def read_file(path, unreadable, too_large):
    """The file's bytes, or ValueError(unreadable) or ValueError(too_large) past MAX_FILE_BYTES."""
    try:
        with open(path, "rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
    except OSError as error:
        raise ValueError(unreadable) from error
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(too_large)
    return data


@dataclass(frozen=True)
class Sticker:
    png: str
    name: str
    bleed_mm: float = 0.0
    trace_source: str = "Automatic"
    threshold: int = 128
    keep_holes: bool = True
    # Studio's Image Effects, kept as settings so the original stays intact:
    # percent changes for brightness, contrast, and saturation, and a hue
    # turn in degrees. They change what is shown and printed, not tracing.
    brightness: int = 0
    contrast: int = 0
    saturation: int = 0
    hue: int = 0

    def validate(self):
        if (not isinstance(self.name, str) or not self.name or len(self.name) > 255
                or type(self.bleed_mm) not in (int, float) or not 0 <= self.bleed_mm <= 5
                or self.trace_source not in SOURCES or type(self.threshold) is not int
                or not 1 <= self.threshold <= 254 or type(self.keep_holes) is not bool
                or any(type(value) is not int or not -100 <= value <= 100
                       for value in (self.brightness, self.contrast, self.saturation))
                or type(self.hue) is not int or not -180 <= self.hue <= 180):
            raise ValueError("Invalid sticker settings.")
        self.image()

    @property
    def effects(self):
        return self.brightness, self.contrast, self.saturation, self.hue

    def image(self):
        """The image as placed: what tracing reads."""
        return _image(self.png)

    def working_image(self):
        """The image at tracing resolution: what the Trace panel and its preview read."""
        return _working_image(self.png)

    def shown_image(self):
        """The image with its effects: what is drawn and printed."""
        return _shown_image(self.png, self.effects)

    def png_bytes(self):
        return _png_bytes(self.png) if not any(self.effects) else _shown_png(self.png, self.effects)


@lru_cache(maxsize=8)
def _shown_image(encoded, effects):
    image = _image(encoded)
    brightness, contrast, saturation, hue = effects
    if not any(effects):
        return image
    from PIL import ImageEnhance
    Image = pillow()
    alpha = image.getchannel("A")
    rgb = image.convert("RGB")
    if hue:
        h, s, v = rgb.convert("HSV").split()
        h = h.point(lambda value: (value + round(hue * 256 / 360)) % 256)
        rgb = Image.merge("HSV", (h, s, v)).convert("RGB")
    for enhancer, amount in ((ImageEnhance.Brightness, brightness), (ImageEnhance.Contrast, contrast),
                             (ImageEnhance.Color, saturation)):
        if amount:
            rgb = enhancer(rgb).enhance(1 + amount / 100)
    rgb.putalpha(alpha)
    return rgb


@lru_cache(maxsize=8)
def _shown_png(encoded, effects):
    data = BytesIO()
    _shown_image(encoded, effects).save(data, "PNG")
    return data.getvalue()


@lru_cache(maxsize=4)
def _png_bytes(encoded):
    if not isinstance(encoded, str) or len(encoded) > MAX_ENCODED_BYTES:
        raise ValueError("The embedded sticker image is too large.")
    return base64.b64decode(encoded, validate=True)


@lru_cache(maxsize=4)
def _image(encoded):
    """Share decoded, read-only artwork across previews, traces and export."""
    Image = pillow()
    data = _png_bytes(encoded)
    try:
        with Image.open(BytesIO(data), formats=("PNG",)) as image:
            if max(image.size) > MAX_EDGE or getattr(image, "n_frames", 1) != 1:
                image = None
            else:
                return image.convert("RGBA")
    except decode_errors() as error:
        raise ValueError("Could not read the sticker image embedded in the project.") from error
    raise ValueError("The project contains an oversized or animated sticker.")


@lru_cache(maxsize=4)
def _working_image(encoded):
    """Downscaled copy of the placed image, decoded once per sticker and shared read-only."""
    image = _image(encoded).copy()
    image.thumbnail((WORKING_EDGE, WORKING_EDGE), pillow().Resampling.LANCZOS)
    return image


def load(path):
    data = read_file(path, f"Could not open {path.name} as a still {FORMAT_NAMES} image.",
                     f"Choose a sticker image file under {MAX_FILE_BYTES // (1024 * 1024)} MiB.")
    return _load(BytesIO(data), path.name)


def load_bytes(data, name):
    """An image held in another file (a .studio3 document's image table), as load reads a file."""
    return _load(BytesIO(data), name)


def _load(file, name):
    Image = pillow()
    from PIL import ImageOps

    refusal = None
    try:
        with Image.open(file, formats=FORMATS) as source:
            if source.width * source.height > MAX_PIXELS:
                refusal = "Choose a sticker image under 24 megapixels."
            elif getattr(source, "n_frames", 1) != 1:
                refusal = f"Choose a still {FORMAT_NAMES} image."
            if refusal:
                raise ValueError(refusal)
            dpi = source.info.get("dpi", (300, 300))
            ppi = dpi[0] if isinstance(dpi, tuple) and dpi and 72 <= dpi[0] <= 2400 else 300
            # exif_transpose copies the image even when there is nothing to turn, so skip it
            # unless the EXIF orientation says to turn the image.
            upright = ImageOps.exif_transpose(source) if source.getexif().get(ORIENTATION_TAG, 1) != 1 else source
            image = upright.convert("RGBA")
            size_mm = tuple(edge * MM_PER_INCH / ppi for edge in image.size)
            image.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
            data = BytesIO()
            image.save(data, "PNG")
    except decode_errors() as error:
        if refusal:
            raise
        raise ValueError(f"Could not open {name} as a still {FORMAT_NAMES} image.") from error
    return Sticker(base64.b64encode(data.getvalue()).decode("ascii"), name), size_mm
