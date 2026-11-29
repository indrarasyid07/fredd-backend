"""Webhook URLs (fitur umum Fase 6): https to public addresses only, never into private networks."""

import pytest

from app.modules.webhooks import delivery


@pytest.mark.parametrize(
    "url",
    [
        "http://203.0.113.10/hook",  # not https
        "https://127.0.0.1/hook",
        "https://10.0.0.5/hook",
        "https://169.254.169.254/latest/meta-data",  # cloud metadata
        "https://[::1]/hook",
        "https:///nohost",
    ],
)
async def test_unsafe_urls_are_refused(url: str) -> None:
    with pytest.raises(delivery.UnsafeUrl):
        await delivery.check_url(url)


async def test_public_address_passes() -> None:
    await delivery.check_url("https://8.8.8.8/hook")


def test_signature_is_hmac_of_timestamp_and_body() -> None:
    sig = delivery.signature("rahasia", "1700000000", b'{"a":1}')
    assert sig.startswith("sha256=") and len(sig) == 7 + 64
    assert sig != delivery.signature("rahasia", "1700000001", b'{"a":1}')
