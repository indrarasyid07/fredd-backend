"""Copy a chat's photos and files to Fluctuz storage (roadmap 3.8, CONV-06).

Runs in the worker, only for a chat with an active topic: a stranger's file is never downloaded,
so it never lands under any organization (tenant isolation). The file is checked (size, and that
its bytes really are the kind it claims) before it is stored. Images are stored without their
metadata (EXIF can hold the place and the phone), with a blur score and a thumbnail (roadmap 5.1,
app/core/images.py).

When Telegram or the storage is down the message keeps its `telegram:<file_id>` reference: the
answer is not lost, and the bot's file id stays valid, so the copy can be made later.
"""

import asyncio
import logging
import uuid
from urllib.parse import urlparse

from app.core import images
from app.core.config import settings
from app.core.storage import get_storage
from app.core.time import now_utc
from app.modules.channels.telegram import BotApi, TelegramError
from app.modules.conversations.models import Message

logger = logging.getLogger(__name__)

MEDIA_KINDS = ("photo", "video", "voice", "document")

# What each kind may really be: (content type, file extension, magic-byte check).
_IMAGES = (
    ("image/jpeg", ".jpg", lambda b: b.startswith(b"\xff\xd8\xff")),
    ("image/png", ".png", lambda b: b.startswith(b"\x89PNG\r\n\x1a\n")),
    ("image/webp", ".webp", lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP"),
)
_ALLOWED = {
    "photo": _IMAGES,
    "video": (("video/mp4", ".mp4", lambda b: b[4:8] == b"ftyp"),),
    "voice": (("audio/ogg", ".ogg", lambda b: b.startswith(b"OggS")),),
    "document": (*_IMAGES, ("application/pdf", ".pdf", lambda b: b.startswith(b"%PDF-"))),
}

# Why a file was refused, kept in the message payload for the reply and the activity log.
TOO_LARGE = "too_large"
WRONG_TYPE = "wrong_type"
BLURRY = "blurry"  # set by the report flow, which decides whether to ask again
# Why a file that was not refused still has no stored copy: the download or the storage
# failed. Kept in the payload (`media_error`) and shown by the AI diagnostics (`ai.errors`).
MEDIA_ERROR = "media_error"


def sniff(kind: str, data: bytes) -> tuple[str, str] | None:
    """(content type, extension) when the bytes match a type allowed for `kind`."""
    for content_type, ext, matches in _ALLOWED.get(kind, ()):
        if matches(data):
            return content_type, ext
    return None


def object_key(workspace_id: uuid.UUID, message: Message, ext: str) -> str:
    when = message.channel_sent_at or now_utc()
    return f"workspaces/{workspace_id}/messages/{when:%Y/%m}/{message.id}{ext}"


async def store(client: BotApi, message: Message, workspace_id: uuid.UUID) -> bytes | None:
    """Copy the message's file to storage and set `media_key`, or mark why it was refused.
    Returns the file's bytes once downloaded and checked, stored or not: a voice note is
    transcribed from them even while the storage is down (the message then keeps its Telegram
    reference, `media_key` stays unset). None when the file was refused or not downloaded."""
    file_id = message.payload.get("file_id")
    if message.kind not in MEDIA_KINDS or not file_id or message.media_key:
        return None
    if (message.payload.get("file_size") or 0) > settings.media_max_bytes:
        message.payload = {**message.payload, "media_refused": TOO_LARGE}
        return None
    try:
        data = await client.download_file(str(file_id), settings.media_max_bytes)
    except TelegramError as exc:
        if exc.status == 413:
            message.payload = {**message.payload, "media_refused": TOO_LARGE}
        else:
            logger.warning("telegram file download failed: %s", exc.status)
            _failed(message, f"telegram download failed: {exc.status} {exc.description}")
        return None
    checked, _ = await _check_and_store(message, workspace_id, data)
    return checked


async def store_bytes(message: Message, workspace_id: uuid.UUID, data: bytes) -> bytes | None:
    """Check, clean and store a file already in hand (downloaded from Telegram, or uploaded by
    the camera page): sets `media_key`, or marks why it was refused. None when not stored."""
    checked, stored = await _check_and_store(message, workspace_id, data)
    return checked if stored else None


def storage_host() -> str:
    """Where files go: the bucket endpoint's host, or the server's own disk."""
    if not settings.storage_enabled:
        return "local disk"
    url = settings.storage_endpoint_url
    return urlparse(url).netloc or url or "s3"


def _failed(message: Message, reason: str) -> None:
    message.payload = {**message.payload, MEDIA_ERROR: reason[:300]}


async def _check_and_store(
    message: Message, workspace_id: uuid.UUID, data: bytes
) -> tuple[bytes | None, bool]:
    """(the checked and cleaned bytes or None when refused, whether they were stored)."""
    if len(data) > settings.media_max_bytes:
        message.payload = {**message.payload, "media_refused": TOO_LARGE}
        return None, False
    found = sniff(message.kind, data)
    if found is None:
        message.payload = {**message.payload, "media_refused": WRONG_TYPE}
        return None, False
    content_type, ext = found
    key = object_key(workspace_id, message, ext)
    extra: dict[str, object] = {}
    thumb: bytes | None = None
    if content_type.startswith("image/"):
        try:
            cleaned = await asyncio.to_thread(images.clean, data, content_type)
        except images.NotAnImage:
            message.payload = {**message.payload, "media_refused": WRONG_TYPE}
            return None, False
        data, thumb = cleaned.data, cleaned.thumbnail
        extra = {"blur_score": cleaned.blur_score, "thumb_key": images.thumb_key(key)}
        if cleaned.fingerprint is not None:
            extra["photo_hash"] = cleaned.fingerprint
        threshold = settings.photo_blur_threshold
        if message.kind == "photo" and threshold > 0 and cleaned.blur_score < threshold:
            extra["blurry"] = True
    try:
        storage = get_storage()
        await storage.put(key, data, content_type)
        if thumb is not None:
            await storage.put(images.thumb_key(key), thumb, "image/jpeg")
    except Exception as exc:  # any storage failure: keep the Telegram reference instead
        logger.warning("media storage failed", exc_info=True)
        _failed(message, f"storage {storage_host()}: {type(exc).__name__}: {exc}")
        return data, False
    message.media_key = key
    message.payload = {
        **message.payload,
        "size_bytes": len(data),
        "content_type": content_type,
        **extra,
    }
    return data, True
