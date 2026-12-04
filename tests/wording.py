"""Helpers for asserting on the bot's wording where it rotates (engine/copy.py)."""

from app.modules.conversations.engine import copy


def confirms(text: str, shown: str) -> bool:
    """`text` ends by asking the worker to confirm `shown`, in any of the rotating wordings
    (a short "got it" for the previous answer may come before it)."""
    return any(text.endswith(copy.confirm_value(shown, turn)) for turn in range(3))
