"""Photos and files from the chat are copied to Fluctuz storage (roadmap 3.8): under the topic's
organization, checked before storing, never for a stranger, and never lost when a copy fails."""

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis import redis
from app.modules.activity.models import ActivityEvent
from app.modules.agent.rules_schemas import suggested_rules
from app.modules.conversations import jobs, media, service
from app.modules.conversations.engine import copy
from app.modules.conversations.models import Message
from app.modules.reports import service as reports
from app.modules.reports.models import Report, ReportPhoto
from app.modules.workspaces.models import Workspace
from tests import images
from tests.api.webhooks.test_telegram_join import _dashed
from tests.api.webhooks.test_telegram_report_flow import (
    Worker,
    _conversation,
    _joined,
    _topic,
)
from tests.conftest import MemoryStorage
from tests.telegram_fixtures import FakeTelegram, telegram_update

JPEG = images.sharp()
PNG = images.sharp("PNG")


class PhotoChat(Worker):
    async def photo(self, file_id: str, *, size: int = 64, group: str | None = None) -> list[str]:
        update = telegram_update("photo", update_id=self._id())
        message: dict[str, Any] = update["message"]
        message["date"] += self.next_id
        message["message_id"] = self.next_id
        message.pop("caption", None)
        message["photo"] = [{"file_id": file_id, "file_unique_id": file_id, "file_size": size}]
        if group:
            message["media_group_id"] = group
        return await self._send(update)


@pytest.fixture(autouse=True)
def _no_album_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "ALBUM_QUIET_SECONDS", 0.0)


@pytest.fixture
def chat(client: AsyncClient, bot: FakeTelegram) -> PhotoChat:
    return PhotoChat(client, bot)


async def _photos(db: AsyncSession) -> list[Message]:
    # Oldest first (UUID v7): without an order Postgres may return the rows in any order.
    rows = await db.scalars(select(Message).where(Message.kind == "photo").order_by(Message.id))
    return list(rows)


async def _to_photo_question(chat: PhotoChat) -> None:
    await chat.say("mulai")
    await chat.share_location()
    await chat.say("Pak Slamet")
    await chat.say("1,5")
    await chat.tap(chat.button("Terserang"))


async def test_photo_answer_is_stored_under_the_organization(
    chat: PhotoChat,
    db: AsyncSession,
    organization: Workspace,
    bot: FakeTelegram,
    media_store: MemoryStorage,
) -> None:
    await _joined(chat, db, organization)
    await _to_photo_question(chat)
    bot.files["photo-1"] = JPEG
    await chat.photo("photo-1")
    await chat.tap("done")
    await chat.tap("submit")

    (message,) = await _photos(db)
    assert message.media_key is not None
    assert message.media_key.startswith(f"workspaces/{organization.id}/messages/")
    assert message.media_key.endswith(f"{message.id}.jpg")
    stored, content_type = media_store.objects[message.media_key]
    assert content_type == "image/jpeg" and stored.startswith(b"\xff\xd8\xff")
    assert images.PLACE not in stored and images.PHONE.encode() not in stored  # EXIF/XMP gone
    thumb = message.media_key.removesuffix(".jpg") + ".thumb.jpg"
    assert media_store.objects[thumb][1] == "image/jpeg"
    photo = await db.scalar(select(ReportPhoto))
    assert photo is not None and photo.object_key == message.media_key
    assert photo.thumb_key == thumb and photo.blur_score is not None and photo.blur_score > 20


async def test_photo_before_start_begins_the_report(
    chat: PhotoChat, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    await _joined(chat, db, organization)
    bot.files.update({"a": JPEG, "b": PNG})
    saved, question = await chat.photo("a", group="album-1")
    assert saved == copy.photo_first_saved(1) and "2/5" in question
    assert await chat.photo("b", group="album-1") == []  # the rest of the album, quietly

    conversation = await _conversation(db)
    keys = [m.media_key for m in await _photos(db)]
    assert conversation.state["answers"]["photos"] == keys
    assert keys[1] is not None and keys[1].endswith(".png")


async def test_stranger_photo_is_never_downloaded(
    chat: PhotoChat, db: AsyncSession, bot: FakeTelegram, media_store: MemoryStorage
) -> None:
    bot.files["x"] = JPEG
    await chat.photo("x")
    assert bot.downloads == [] and media_store.objects == {}
    (message,) = await _photos(db)
    assert message.media_key is None and message.workspace_id is None


async def test_large_or_fake_photo_is_refused(
    chat: PhotoChat, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    await _joined(chat, db, organization)
    await _to_photo_question(chat)
    assert await chat.photo("big", size=25 * 1024 * 1024) == [copy.MEDIA_TOO_LARGE]
    assert bot.downloads == []  # refused from the size Telegram announced
    bot.files["fake"] = b"<html>not a photo</html>"
    assert await chat.photo("fake") == [copy.MEDIA_WRONG_TYPE]
    bot.files["broken"] = b"\xff\xd8\xff\xe0" + b"\x00" * 60  # starts like a JPEG, is not one
    assert await chat.photo("broken") == [copy.MEDIA_WRONG_TYPE]
    assert "photos" not in (await _conversation(db)).state["answers"]


async def test_failed_download_keeps_the_telegram_reference(
    chat: PhotoChat, db: AsyncSession, organization: Workspace, media_store: MemoryStorage
) -> None:
    await _joined(chat, db, organization)
    await _to_photo_question(chat)
    await chat.photo("gone")  # not in bot.files: Telegram answers an error
    assert media_store.objects == {}
    assert (await _conversation(db)).state["answers"]["photos"] == ["telegram:gone"]


@pytest.mark.parametrize(
    ("kind", "data", "found"),
    [
        ("photo", b"\xff\xd8\xff\xe0", ("image/jpeg", ".jpg")),
        ("photo", b"\x89PNG\r\n\x1a\n", ("image/png", ".png")),
        ("photo", b"RIFF\x00\x00\x00\x00WEBPVP8 ", ("image/webp", ".webp")),
        ("photo", b"%PDF-1.7", None),
        ("document", b"%PDF-1.7", ("application/pdf", ".pdf")),
        ("video", b"\x00\x00\x00\x18ftypmp42", ("video/mp4", ".mp4")),
        ("voice", b"OggS\x00", ("audio/ogg", ".ogg")),
        ("document", b"MZ\x90\x00", None),  # an executable is never stored
    ],
)
def test_sniff_checks_the_real_bytes(kind: str, data: bytes, found: Any) -> None:
    assert media.sniff(kind, data) == found


async def _album(
    chat: PhotoChat, db: AsyncSession, bot: FakeTelegram, files: list[str]
) -> list[str]:
    """Send an album the way Telegram does, one update per photo, and process it in one run:
    while a run holds the chat lock, the other photos' jobs only store them."""
    for f in files:
        bot.files[f] = JPEG
    first = await db.scalar(select(Message).where(Message.direction == "in").limit(1))
    assert first is not None
    key = jobs._lock_key(str(first.channel_id), first.chat_id)
    await redis.set(key, "held")
    for f in files:
        assert await chat.photo(f, group="album-9") == []
    await redis.delete(key)
    before = len(bot.sent)
    await jobs.process_chat_job(str(first.channel_id), first.chat_id)
    return [out.text for _, out in bot.sent[before:]]


async def test_album_on_the_photo_question_gets_one_answer(
    chat: PhotoChat, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    await _joined(chat, db, organization)
    await _to_photo_question(chat)
    replies = await _album(chat, db, bot, ["p1", "p2"])

    assert replies == [copy.media_received("photo", 2, True)]
    assert len((await _conversation(db)).state["answers"]["photos"]) == 2


async def test_album_over_the_limit_keeps_the_first_photos_quietly(
    chat: PhotoChat, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    await _joined(chat, db, organization)
    await _to_photo_question(chat)
    replies = await _album(chat, db, bot, ["p1", "p2", "p3", "p4"])

    # The third photo fills the field and moves on; the fourth gets one note, no "draft" reply.
    assert len(replies) == 2 and replies[-1] == copy.media_extra_ignored(3)
    assert copy.DRAFT_EXISTS not in replies
    conversation = await _conversation(db)
    assert len(conversation.state["answers"]["photos"]) == 3
    assert conversation.step != "photos"


async def test_chat_waits_while_an_album_is_arriving(
    chat: PhotoChat,
    db: AsyncSession,
    organization: Workspace,
    bot: FakeTelegram,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _joined(chat, db, organization)
    first = await db.scalar(select(Message).where(Message.direction == "in").limit(1))
    assert first is not None
    channel_id, chat_id = first.channel_id, first.chat_id
    assert await service.album_wait(db, channel_id, chat_id) == 0.0  # no album

    key = jobs._lock_key(str(channel_id), chat_id)
    await redis.set(key, "held")  # store without processing
    bot.files["p1"] = JPEG
    await chat.photo("p1", group="album-7")
    monkeypatch.setattr(service, "ALBUM_QUIET_SECONDS", 30.0)
    assert 25.0 < await service.album_wait(db, channel_id, chat_id) <= 30.0
    await redis.delete(key)


async def test_blurry_photo_is_asked_again_once_then_kept(
    chat: PhotoChat, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    await _joined(chat, db, organization)
    await _to_photo_question(chat)
    bot.files.update({"b1": images.blurry(), "b2": images.blurry()})

    assert await chat.photo("b1") == [copy.PHOTO_BLURRY]
    assert "photos" not in (await _conversation(db)).state["answers"]
    assert await chat.photo("b2") != [copy.PHOTO_BLURRY]  # they could not do better: kept
    await chat.tap("done")
    await chat.tap("submit")

    first, second = await _photos(db)
    assert first.payload["media_refused"] == "blurry" and first.payload["blurry"] is True
    assert "media_refused" not in second.payload
    photo = await db.scalar(select(ReportPhoto))
    assert photo is not None and photo.object_key == second.media_key
    assert photo.blur_score is not None and photo.blur_score < 20


async def test_blurry_photos_in_a_row_hand_the_chat_to_an_admin(
    chat: PhotoChat, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    rules = [r.model_dump(mode="json") for r in suggested_rules()]
    for rule in rules:
        rule["enabled"] = rule["id"] == "blurry-photos"  # three in a row → admin
    organization.settings = {**organization.settings, "agent_rules": {"rules": rules}}
    await db.commit()
    await _joined(chat, db, organization)
    await _to_photo_question(chat)
    bot.files.update({f"b{i}": images.blurry() for i in range(3)})

    assert await chat.photo("b0") == [copy.PHOTO_BLURRY]
    await chat.photo("b1")  # kept
    assert await chat.photo("b2") == [copy.HELP_SENT]
    assert (await _conversation(db)).status == "needs_help"


async def test_blurry_photo_in_an_album_is_not_asked_again(
    chat: PhotoChat, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    await _joined(chat, db, organization)
    await _to_photo_question(chat)
    bot.files.update({"p1": images.blurry(), "p2": JPEG})
    for f in ("p1", "p2"):
        assert copy.PHOTO_BLURRY not in await chat.photo(f, group="album-3")
    assert len((await _conversation(db)).state["answers"]["photos"]) == 2


async def _report_with_photo(chat: PhotoChat, bot: FakeTelegram, file_id: str, data: bytes) -> None:
    await _to_photo_question(chat)
    bot.files[file_id] = data
    await chat.photo(file_id)
    await chat.tap("done")
    await chat.tap("submit")


async def _reports(db: AsyncSession) -> list[Report]:
    return list(await db.scalars(select(Report).order_by(Report.received_at, Report.id)))


async def test_a_photo_from_an_earlier_report_sends_the_new_report_to_review(
    chat: PhotoChat, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    await _joined(chat, db, organization)
    await _report_with_photo(chat, bot, "visit-1", images.field())
    # A week later the same photo again, resized and recompressed by the phone.
    await _report_with_photo(chat, bot, "visit-2", images.resent())

    first, second = await _reports(db)
    assert first.review_reasons == [] and first.review_status == "auto_approved"
    assert second.needs_review and second.review_status == "needs_review"
    assert second.review_reasons == [f"duplicate_photo:{first.code}"]

    detail = await reports.get_report_detail(db, organization.id, second.id)
    assert detail.review.reasons == [f"Foto sama dengan laporan {first.code}"]
    (photo,) = detail.photos
    assert photo.duplicate_of is not None
    assert (photo.duplicate_of.report_id, photo.duplicate_of.code) == (first.id, first.code)
    earlier = await reports.get_report_detail(db, organization.id, first.id)
    assert earlier.photos[0].duplicate_of is None  # the first one is not the copy
    received = await db.scalar(
        select(ActivityEvent)
        .where(ActivityEvent.type == "report_received")
        .where(ActivityEvent.details["report_id"].astext == str(second.id))
    )
    assert received is not None and received.status == "needs_review"


async def test_a_new_photo_is_not_flagged(
    chat: PhotoChat, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    await _joined(chat, db, organization)
    await _report_with_photo(chat, bot, "visit-1", images.field())
    await _report_with_photo(chat, bot, "visit-2", images.field(seed=11))
    second = (await _reports(db))[1]
    assert second.review_reasons == [] and second.review_status == "auto_approved"


async def test_photos_of_another_organization_are_never_compared(
    chat: PhotoChat, db: AsyncSession, organization: Workspace, bot: FakeTelegram
) -> None:
    """One person reporting for two organizations sends the same photo to both: each
    organization's photos are only compared with its own."""
    await _joined(chat, db, organization)
    await _report_with_photo(chat, bot, "visit-1", images.field())
    other = Workspace(name="Dinas Peternakan Garut", type="organization")
    db.add(other)
    await db.flush()
    await chat.say(_dashed(await _topic(db, other, "Survei Garut")))
    await chat.tap(next(b for b in chat.buttons() if b.startswith("join:keep:")))
    await _report_with_photo(chat, bot, "visit-2", images.field())

    first, second = await _reports(db)
    assert second.workspace_id == other.id
    assert first.review_reasons == [] and second.review_reasons == []


async def test_the_check_can_be_turned_off(
    chat: PhotoChat,
    db: AsyncSession,
    organization: Workspace,
    bot: FakeTelegram,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "photo_duplicate_distance", -1)
    await _joined(chat, db, organization)
    await _report_with_photo(chat, bot, "visit-1", images.field())
    await _report_with_photo(chat, bot, "visit-2", images.field())
    assert all(r.review_reasons == [] for r in await _reports(db))
