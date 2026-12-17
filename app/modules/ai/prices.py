"""What a model call costs, in US dollars, from the usage the provider reported.

Prices are per million tokens, or per minute of audio for speech models billed by time (Whisper).
The table holds OpenAI's standard prices as published on 17 December 2026
(developers.openai.com/api/docs/pricing). `AI_PRICES` adds or replaces models without a release:
the open-weight models planned next (Gemma on OpenRouter, Whisper on Groq) are priced there
from their provider's price page, in the shape `{"<model>": {"input": …, "output": …}}` or
`{"<model>": {"per_minute": …}}`. A model with no price costs None:
the call is still logged, with its tokens, and can be priced later.
"""

import json
import logging
from decimal import Decimal
from functools import cache
from typing import TypedDict

from app.core.config import settings

logger = logging.getLogger(__name__)


class Price(TypedDict, total=False):
    input: float  # per 1M input tokens (text and images)
    cached_input: float  # per 1M input tokens served from the provider's cache
    output: float  # per 1M output tokens
    audio_input: float  # per 1M audio input tokens (speech models billed by tokens)
    per_minute: float  # per minute of audio (speech models billed by time)


PRICES: dict[str, Price] = {
    "gpt-5.4": {"input": 2.50, "cached_input": 0.25, "output": 15.00},
    "gpt-5.4-mini": {"input": 0.75, "cached_input": 0.075, "output": 4.50},
    "gpt-5.4-nano": {"input": 0.20, "cached_input": 0.02, "output": 1.25},
    "gpt-4.1-mini": {"input": 0.40, "cached_input": 0.10, "output": 1.60},
    "gpt-4o-mini": {"input": 0.15, "cached_input": 0.075, "output": 0.60},
    "gpt-4o-transcribe": {"audio_input": 6.00, "input": 2.50, "output": 10.00},
    "gpt-4o-mini-transcribe": {"audio_input": 3.00, "input": 1.25, "output": 5.00},
}

_MILLION = Decimal(1_000_000)


@cache
def _extra() -> dict[str, Price]:
    if not settings.ai_prices:
        return {}
    try:
        extra = json.loads(settings.ai_prices)
    except json.JSONDecodeError:
        logger.warning("AI_PRICES is not JSON: ignored")
        return {}
    return extra if isinstance(extra, dict) else {}


def price_of(model: str) -> Price | None:
    return _extra().get(model) or PRICES.get(model)


def cost(
    model: str,
    *,
    input_tokens: int | None = None,
    cached_tokens: int | None = None,
    output_tokens: int | None = None,
    audio_tokens: int | None = None,
    audio_seconds: float | None = None,
) -> Decimal | None:
    """The call's price, or None when the model has no price or the usage it is billed on is
    missing (a provider that reports no tokens)."""
    price = price_of(model)
    if price is None:
        return None
    if "per_minute" in price:
        if audio_seconds is None:
            return None
        return _round(Decimal(str(price["per_minute"])) * Decimal(str(audio_seconds)) / 60)
    if input_tokens is None and output_tokens is None:
        return None
    audio = audio_tokens or 0
    cached = cached_tokens or 0
    plain = max((input_tokens or 0) - audio - cached, 0)
    total = (
        plain * _rate(price, "input")
        + cached * _rate(price, "cached_input", fallback="input")
        + audio * _rate(price, "audio_input", fallback="input")
        + (output_tokens or 0) * _rate(price, "output")
    )
    return _round(total / _MILLION)


def _rate(price: Price, key: str, *, fallback: str | None = None) -> Decimal:
    value = price.get(key)
    if value is None and fallback is not None:
        value = price.get(fallback)
    return Decimal(str(value or 0))


def _round(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.000001"))
