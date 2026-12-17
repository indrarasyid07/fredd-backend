import io

import pytest
from PIL import Image

from app.core import images
from tests import images as samples


@pytest.mark.parametrize(("fmt", "content_type"), [("JPEG", "image/jpeg"), ("PNG", "image/png")])
def test_metadata_is_removed_and_the_photo_turned_upright(fmt: str, content_type: str) -> None:
    cleaned = images.clean(samples.sharp(fmt), content_type)

    out = Image.open(io.BytesIO(cleaned.data))
    assert out.format == fmt
    assert out.size == (240, 320)  # EXIF orientation applied, then dropped
    assert "exif" not in out.info and "xmp" not in out.info
    assert samples.PHONE.encode() not in cleaned.data and samples.PLACE not in cleaned.data


def test_blurry_photo_scores_below_the_threshold() -> None:
    sharp = images.clean(samples.sharp(), "image/jpeg").blur_score
    blurry = images.clean(samples.blurry(), "image/jpeg").blur_score
    assert blurry < 20 <= sharp


def test_thumbnail_is_small() -> None:
    thumb = Image.open(io.BytesIO(images.clean(samples.sharp(), "image/jpeg").thumbnail))
    assert thumb.format == "JPEG" and max(thumb.size) == images.THUMB_SIDE


def test_bytes_that_only_start_like_a_photo_are_refused() -> None:
    with pytest.raises(images.NotAnImage):
        images.clean(b"\xff\xd8\xff\xe0" + b"\x00" * 60, "image/jpeg")


def test_thumbnail_key_sits_beside_the_photo() -> None:
    key = "workspaces/w/messages/2026/12/m.jpg"
    assert images.thumb_key(key) == "workspaces/w/messages/2026/12/m.thumb.jpg"
    assert images.is_image_key(key) and not images.is_image_key(images.thumb_key(key))
    assert not images.is_image_key("workspaces/w/messages/2026/12/m.ogg")


def _distance(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def test_a_resent_photo_keeps_its_fingerprint_and_another_does_not() -> None:
    first = images.clean(samples.field(), "image/jpeg").fingerprint
    resent = images.clean(samples.resent(), "image/jpeg").fingerprint
    other = images.clean(samples.field(seed=11), "image/jpeg").fingerprint
    assert first is not None and resent is not None and other is not None
    assert len(first) == 16
    assert _distance(first, resent) <= 3  # resized and recompressed: the same photo
    assert _distance(first, other) >= 12


def test_an_almost_flat_photo_has_no_fingerprint() -> None:
    # Every covered-lens photo would otherwise share one fingerprint.
    assert images.clean(samples.dark(), "image/jpeg").fingerprint is None
