"""Photos from the in-chat camera page (a Telegram Mini App opened by "📷 Buka kamera").

The page uploads one JPEG at a time with the launch data Telegram signed. The photo becomes an
ordinary inbound photo message of that chat, already checked, cleaned and stored like a photo sent
in the chat (`media.store_bytes`), and the chat is processed as usual: the report flow takes it as
the answer and replies in the chat. So blur checks, photo counts, album limits and "Selesai" all
behave exactly as for a photo sent with 📎.

Tenant isolation as for chat media: a chat without an active topic stores nothing.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.time import now_utc
from app.modules.channels import service as channels
from app.modules.channels.telegram_webapp import WebAppUser
from app.modules.conversations import errors, media, service
from app.modules.conversations.models import Message
from app.modules.extension_workers import service as workers

KIND = "photo"


@dataclass(frozen=True)
class Received:
    channel_id: uuid.UUID
    chat_id: str


async def receive_photo(db: AsyncSession, user: WebAppUser, data: bytes) -> Received:
    """Store the photo as a new inbound message of the user's private chat with the bot (in a
    private chat the chat id is the user id). The caller queues the chat for processing."""
    channel = await channels.telegram_channel(db)
    chat_id = user.user_id
    if await service.count_message(channel.id, chat_id) > service.MAX_MESSAGES_PER_MINUTE:
        raise errors.CameraTooMany()
    if len(data) > settings.media_max_bytes:
        raise errors.CameraPhotoTooLarge()
    assignment = await workers.active_assignment(db, channel.id, chat_id)
    if assignment is None:
        raise errors.CameraNoTopic()
    message = Message(
        id=uuid.uuid7(),  # the storage key needs it before the row exists
        direction="in",
        channel_id=channel.id,
        chat_id=chat_id,
        kind=KIND,
        external_id=f"camera:{uuid.uuid7()}",
        channel_sent_at=now_utc(),
        payload={
            "source": "camera",
            "user_id": user.user_id,
            "username": user.username,
            "name": user.name,
        },
    )
    # Stored first, saved after: a refused photo leaves no message behind, and the page says why.
    if await media.store_bytes(message, assignment.workspace_id, data) is None:
        refused = message.payload.get("media_refused")
        if refused == media.TOO_LARGE:
            raise errors.CameraPhotoTooLarge()
        if refused == media.WRONG_TYPE:
            raise errors.CameraNotAPhoto()
        raise errors.CameraStorageDown()
    db.add(message)
    await db.commit()
    return Received(channel.id, chat_id)
