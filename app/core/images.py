"""Clean a photo before it is stored (roadmap 5.1).

- Metadata goes: EXIF can hold where the photo was taken and on which phone. The image is
  turned upright first (EXIF orientation), then saved again without EXIF or XMP.
- A blur score: the variance of edges (a Laplacian filter) on a smaller grey copy. Sharp photos
  have many strong edges; blurry ones score low. The threshold is `PHOTO_BLUR_THRESHOLD`.
- A small thumbnail for galleries.
- A fingerprint (difference hash): 64 bits saying, on a 9×8 grey copy, whether each pixel is
  brighter than the one to its right. Recompressing, resizing or brightening a photo changes
  at most a few bits; a different photo changes about half. Reports reusing a photo are found
  by comparing fingerprints (reports.duplicates).

Pillow is synchronous and CPU-bound: callers run `clean` in a thread.
"""

import io
from dataclasses import dataclass

from PIL import Image, ImageFilter, ImageOps, ImageStat, UnidentifiedImageError

# Larger images are refused before decoding (a small file can claim a huge size).
MAX_PIXELS = 50_000_000
THUMB_SIDE = 192  # shown at 96 px, sharp on high-density screens
_BLUR_SIDE = 800
_LAPLACIAN = ImageFilter.Kernel((3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), scale=1, offset=128)
_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}


def thumb_key(key: str) -> str:
    """Where the thumbnail of the stored image `key` is kept."""
    return key.rsplit(".", 1)[0] + ".thumb.jpg"


def is_image_key(key: str) -> bool:
    return key.rsplit(".", 1)[-1] in ("jpg", "png", "webp") and not key.endswith(".thumb.jpg")


class NotAnImage(Exception):
    """The bytes start like an image but do not decode as one."""


@dataclass(frozen=True)
class CleanImage:
    data: bytes  # same format as the original, without metadata
    blur_score: float
    thumbnail: bytes  # JPEG
    # None for an almost flat image (black, one colour), whose fingerprint says nothing.
    fingerprint: str | None = None


def clean(data: bytes, content_type: str) -> CleanImage:
    fmt = _FORMATS[content_type]
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.width * img.height > MAX_PIXELS:
                raise NotAnImage("too many pixels")
            img.load()
            upright = ImageOps.exif_transpose(img)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise NotAnImage(str(exc)) from exc
    if fmt == "JPEG" and upright.mode not in ("RGB", "L"):
        upright = upright.convert("RGB")
    out = io.BytesIO()
    # Nothing from `info` is passed on, so EXIF, XMP and comments are not written.
    upright.save(out, fmt, **({"quality": 90} if fmt in ("JPEG", "WEBP") else {}))
    return CleanImage(out.getvalue(), blur_score(upright), thumbnail(upright), fingerprint(upright))


def blur_score(img: Image.Image) -> float:
    gray = img.convert("L")
    gray.thumbnail((_BLUR_SIDE, _BLUR_SIDE))
    return round(ImageStat.Stat(gray.filter(_LAPLACIAN)).var[0], 1)


# Below this spread of grey levels on the 9×8 copy the image is too flat to fingerprint: a covered
# lens, one colour, a low-contrast blur. Such a copy's bits follow noise, so a resent copy would
# not match, and dark photos with the same vignette would match each other. Field photos measure
# 25 and up.
_FLAT_STDDEV = 8.0


def fingerprint(img: Image.Image) -> str | None:
    """The image's difference hash as 16 hex digits, or None when the image is flat."""
    small = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    if ImageStat.Stat(small).stddev[0] < _FLAT_STDDEV:
        return None
    px = small.tobytes()
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return f"{bits:016x}"


def thumbnail(img: Image.Image) -> bytes:
    small = img.convert("RGB")
    small.thumbnail((THUMB_SIDE, THUMB_SIDE))
    out = io.BytesIO()
    small.save(out, "JPEG", quality=80)
    return out.getvalue()
