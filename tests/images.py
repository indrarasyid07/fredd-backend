"""Small real photos for tests: a sharp one (lines on a field) and a blurred copy, with EXIF that
names a phone and a place, so tests can check it is removed (roadmap 5.1)."""

import io
import random
from functools import cache

from PIL import Image, ImageDraw, ImageFilter

PHONE = "PhoneCo X1"
PLACE = b"GPS -6.9175,107.6191"


@cache
def _picture() -> Image.Image:
    rnd = random.Random(7)
    img = Image.new("RGB", (320, 240), (90, 140, 60))
    draw = ImageDraw.Draw(img)
    for _ in range(120):
        x, y = rnd.randint(0, 320), rnd.randint(0, 240)
        shade = rnd.randint(0, 255)
        end = (x + rnd.randint(-40, 40), y + rnd.randint(-40, 40))
        draw.line((x, y, *end), fill=(shade, shade, shade), width=rnd.randint(1, 3))
    return img


def _encode(img: Image.Image, fmt: str) -> bytes:
    exif = Image.Exif()
    exif[0x010F] = PHONE  # Make
    exif[0x0112] = 6  # Orientation: turn 90 degrees to show it upright
    out = io.BytesIO()
    img.save(out, fmt, exif=exif.tobytes(), xmp=b"<x:xmpmeta>" + PLACE + b"</x:xmpmeta>")
    return out.getvalue()


def sharp(fmt: str = "JPEG") -> bytes:
    return _encode(_picture(), fmt)


def blurry(fmt: str = "JPEG") -> bytes:
    return _encode(_picture().filter(ImageFilter.GaussianBlur(4)), fmt)
