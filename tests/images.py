"""Small real photos for tests: a sharp one (lines on a field) and a blurred copy, with EXIF that
names a phone and a place, so tests can check it is removed (roadmap 5.1)."""

import io
import random
from functools import cache

from PIL import Image, ImageDraw, ImageFilter

PHONE = "PhoneCo X1"
PLACE = b"GPS -6.9175,107.6191"


@cache
def _picture(seed: int = 7) -> Image.Image:
    rnd = random.Random(seed)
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


@cache
def _scene(seed: int) -> Image.Image:
    """A field photo's broad shapes: sky over ground, trees and shadows, then fine lines."""
    rnd = random.Random(seed)
    img = Image.new("RGB", (640, 480), (70, 120, 50))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, 640, rnd.randint(120, 220)), fill=(170, 200, 230))
    for _ in range(8):
        x, y, size = rnd.randint(0, 640), rnd.randint(100, 480), rnd.randint(40, 140)
        shade = rnd.randint(20, 120)
        draw.ellipse((x, y, x + size, y + size), fill=(shade, shade + 30, shade))
    for _ in range(200):
        x, y = rnd.randint(0, 640), rnd.randint(0, 480)
        shade = rnd.randint(40, 200)
        draw.line((x, y, x + rnd.randint(-15, 15), y + rnd.randint(-15, 15)), fill=(shade,) * 3)
    return img


def field(seed: int = 7) -> bytes:
    """A field photo with enough contrast to be fingerprinted; another seed, another field."""
    return _encode(_scene(seed), "JPEG")


def resent(seed: int = 7) -> bytes:
    """`field` as a chat app sends it again: already upright, smaller and recompressed, without
    metadata (`_encode` marks the original to be turned 90 degrees)."""
    small = _scene(seed).transpose(Image.Transpose.ROTATE_270).resize((240, 320))
    out = io.BytesIO()
    small.save(out, "JPEG", quality=45)
    return out.getvalue()


def dark() -> bytes:
    """A photo taken with the lens covered: almost one colour."""
    out = io.BytesIO()
    Image.new("RGB", (320, 240), (6, 6, 8)).save(out, "JPEG")
    return out.getvalue()
