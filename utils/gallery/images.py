"""Validate screenshot contents and produce Coastal Craft gallery WebP assets."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError


MAX_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 32_000_000
MAX_DIMENSION = 12_000
FORMATS = ("PNG", "JPEG", "WEBP")


class InvalidScreenshot(ValueError):
    """The attachment is outside the supported screenshot limits."""


@dataclass(frozen=True)
class Asset:
    data: bytes
    width: int
    height: int


@dataclass(frozen=True)
class Screenshot:
    original_hash: str
    image: Asset
    thumbnail: Asset


def _encode(image, long_edge, quality):
    scaled = image.copy()
    scaled.thumbnail((long_edge, long_edge), Image.Resampling.LANCZOS)
    output = BytesIO()
    scaled.save(output, format="WEBP", quality=quality, method=4)
    return Asset(output.getvalue(), *scaled.size)


def _reusable_webp(data):
    # Only retain standard image and alpha chunks. Unknown chunks may hold
    # metadata, even when Pillow does not expose it in Image.info.
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return False
    if int.from_bytes(data[4:8], "little") + 8 != len(data):
        return False
    offset = 12
    while offset + 8 <= len(data):
        if data[offset:offset + 4] not in {b"VP8 ", b"VP8L", b"VP8X", b"ALPH"}:
            return False
        length = int.from_bytes(data[offset + 4:offset + 8], "little")
        offset += 8 + length + (length % 2)
    return offset == len(data)


def prepare_screenshot(data: bytes) -> Screenshot:
    if not 0 < len(data) <= MAX_BYTES:
        raise InvalidScreenshot("The screenshot must be no larger than 20 MiB.")
    try:
        with Image.open(BytesIO(data), formats=FORMATS) as source:
            width, height = source.size
            if max(width, height) > MAX_DIMENSION or width * height > MAX_PIXELS:
                raise InvalidScreenshot("The screenshot exceeds the pixel limit.")
            if getattr(source, "is_animated", False):
                raise InvalidScreenshot("Choose a still screenshot.")
            source.verify()
        with Image.open(BytesIO(data), formats=FORMATS) as source:
            source.load()
            oriented = ImageOps.exif_transpose(source)
            mode = "RGBA" if oriented.has_transparency_data else "RGB"
            pixels = oriented.convert(mode)
            pixels.info.clear()
            if source.format == "WEBP" and max(pixels.size) <= 1800 and _reusable_webp(data):
                image = Asset(data, *pixels.size)
            else:
                image = _encode(pixels, 1800, 85)
            thumbnail = _encode(pixels, 520, 78)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, OverflowError) as error:
        raise InvalidScreenshot("Choose a valid PNG, JPEG, or WebP screenshot.") from error
    return Screenshot(sha256(data).hexdigest(), image, thumbnail)
