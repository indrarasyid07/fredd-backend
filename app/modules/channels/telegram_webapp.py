"""Telegram Mini Apps (the in-chat camera page): checking the launch data Telegram signs.

Telegram hands a Mini App its `initData`, a query string signed with the bot's token
(core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app):

    secret = HMAC_SHA256(key="WebAppData", msg=bot_token)
    hash   = hex(HMAC_SHA256(key=secret, msg="\\n".join(sorted("k=v" for every field but hash))))

A valid hash proves the page was opened by this Telegram user from our bot, so the user id in it
can be trusted like the sender of a webhook update. `auth_date` bounds how long it stays valid.
"""

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import parse_qsl

# A camera page stays open for one report at most; a day leaves room for slow fieldwork.
MAX_AGE = timedelta(hours=24)


@dataclass(frozen=True)
class WebAppUser:
    user_id: str
    username: str | None
    name: str | None


def _secret(bot_token: str) -> bytes:
    return hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()


def sign(fields: dict[str, str], bot_token: str) -> str:
    """The `hash` Telegram would put on these fields (tests and the devtools build init data)."""
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    return hmac.new(_secret(bot_token), check.encode(), hashlib.sha256).hexdigest()


def verify(init_data: str, bot_token: str, now: datetime) -> WebAppUser | None:
    """The user who opened the Mini App, or None when the data is missing, forged or stale."""
    if not init_data or not bot_token:
        return None
    try:
        fields = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError:
        return None
    given = fields.pop("hash", "")
    if not given or not hmac.compare_digest(sign(fields, bot_token), given):
        return None
    try:
        signed_at = datetime.fromtimestamp(int(fields.get("auth_date", "")), now.tzinfo)
        user = json.loads(fields.get("user", ""))
    except ValueError:
        return None
    if not isinstance(user, dict) or "id" not in user:
        return None
    if now - signed_at > MAX_AGE or signed_at - now > timedelta(minutes=5):
        return None
    names = (user.get("first_name"), user.get("last_name"))
    return WebAppUser(
        user_id=str(user["id"]),
        username=user.get("username"),
        name=" ".join(n for n in names if n) or None,
    )
