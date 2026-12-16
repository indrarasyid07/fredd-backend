"""The in-chat camera page (Telegram Mini App): "📷 Buka kamera" on photo questions, and its
upload, which must behave exactly like a photo sent in the chat."""

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, settings
from app.modules.channels import telegram, telegram_webapp
from app.modules.conversations.engine import copy
from app.modules.conversations.engine.types import Button, Outbound
from app.modules.conversations.models import Message
from app.modules.workspaces.models import Workspace
from tests import images
from tests.api.webhooks.test_telegram_media import (
    JPEG,
    PhotoChat,
    _no_album_pause,  # noqa: F401
    _photos,
    _to_photo_question,
    chat,  # noqa: F401
)
from tests.api.webhooks.test_telegram_report_flow import _conversation, _joined
from tests.conftest import MemoryStorage
from tests.telegram_fixtures import FakeTelegram

TOKEN = "123456:test-bot-token"
CAMERA = "https://app.fluctuz.test/tg/camera"
URL = "/api/v1/telegram-camera/photos"
USER = {"id": 700100200, "first_name": "Budi", "last_name": "Santoso", "username": "budi_tani"}


@pytest.fixture(autouse=True)
def _camera_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "telegram_bot_token", TOKEN)
    monkeypatch.setattr(Settings, "telegram_camera_url", property(lambda self: CAMERA))


def _init_data(
    user: dict[str, object] | None = None, *, age: timedelta = timedelta(), token: str = TOKEN
) -> str:
    when = datetime.now(UTC) - age
    fields = {
        "auth_date": str(int(when.timestamp())),
        "query_id": "AAH-test",
        "user": json.dumps(user or USER, separators=(",", ":")),
    }
    fields["hash"] = telegram_webapp.sign(fields, token)

    return urlencode(fields)


async def _upload(client: AsyncClient, data: bytes = JPEG, init_data: str | None = None) -> int:
    headers = {"X-Telegram-Init-Data": _init_data() if init_data is None else init_data}
    response = await client.post(URL, content=data, headers=headers)
    return response.status_code


# --- Signed launch data -------------------------------------------------------------------------


def test_signed_launch_data_names_the_user() -> None:
    user = telegram_webapp.verify(_init_data(), TOKEN, datetime.now(UTC))
    assert user == telegram_webapp.WebAppUser("700100200", "budi_tani", "Budi Santoso")


@pytest.mark.parametrize(
    "init_data",
    [
        "",
        "auth_date=1&user=%7B%7D",  # no hash
        _init_data(token="999:another-bot"),  # signed for another bot
        _init_data(age=timedelta(days=2)),  # stale
        _init_data().replace("Budi", "Andi"),  # changed after signing
    ],
)
def test_forged_or_stale_launch_data_is_refused(init_data: str) -> None:
    assert telegram_webapp.verify(init_data, TOKEN, datetime.now(UTC)) is None


# --- The button ---------------------------------------------------------------------------------


def test_photo_question_gets_the_camera_button() -> None:
    out = Outbound("4/5 Foto lahannya", (Button("Lewati", "skip"),), ask_photo=True)
    markup = telegram.reply_markup(out)
    assert markup == {
        "inline_keyboard": [
            [{"text": telegram.OPEN_CAMERA, "web_app": {"url": CAMERA}}],
            [{"text": "Lewati", "callback_data": "skip"}],
        ]
    }
    assert telegram.reply_markup(Outbound("Foto lahannya", ask_photo=True)) == {
        "inline_keyboard": [[{"text": telegram.OPEN_CAMERA, "web_app": {"url": CAMERA}}]]
    }


def test_no_camera_button_without_an_https_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Settings, "telegram_camera_url", property(lambda self: ""))
    assert telegram.reply_markup(Outbound("Foto lahannya", ask_photo=True)) == {
        "remove_keyboard": True
    }


async def test_the_photo_question_asks_for_the_camera(
    chat: PhotoChat,  # noqa: F811
    db: AsyncSession,
    organization: Workspace,
    bot: FakeTelegram,
) -> None:
    await _joined(chat, db, organization)
    await _to_photo_question(chat)
    question = bot.sent[-1][1]
    assert question.ask_photo and "foto" in question.text
    bot.files["p1"] = JPEG
    await chat.photo("p1")
    received = bot.sent[-1][1]
    assert received.text.startswith("Foto ke-1") and received.ask_photo  # room for another
    # Stored with the reply, so a resend or the admin's inbox keeps the button.
    row = await db.scalar(
        select(Message).where(Message.direction == "out").order_by(Message.id.desc())
    )
    assert row is not None and row.payload["ask_photo"] is True


# --- The upload ---------------------------------------------------------------------------------


async def test_camera_photo_answers_the_question_like_a_chat_photo(
    chat: PhotoChat,  # noqa: F811
    client: AsyncClient,
    db: AsyncSession,
    organization: Workspace,
    bot: FakeTelegram,
    media_store: MemoryStorage,
) -> None:
    await _joined(chat, db, organization)
    await _to_photo_question(chat)
    before = len(bot.sent)
    assert await _upload(client) == 200

    (message,) = await _photos(db)
    assert message.payload["source"] == "camera" and message.chat_id == "700100200"
    assert message.media_key is not None
    assert message.media_key.startswith(f"workspaces/{organization.id}/messages/")
    stored, content_type = media_store.objects[message.media_key]
    assert content_type == "image/jpeg" and images.PLACE not in stored  # cleaned like any photo
    assert message.workspace_id == organization.id and message.processed_at is not None
    # The bot answers in the chat, as for a photo sent with 📎.
    assert [out.text for _, out in bot.sent[before:]][0].startswith("Foto ke-1")
    assert (await _conversation(db)).state["answers"]["photos"] == [message.media_key]

    await chat.tap("done")
    (summary,) = [out.text for _, out in bot.sent[-1:]]
    assert summary.startswith("Ini laporannya")


async def test_camera_photo_before_mulai_starts_the_report(
    chat: PhotoChat,  # noqa: F811
    client: AsyncClient,
    db: AsyncSession,
    organization: Workspace,
    bot: FakeTelegram,
    media_store: MemoryStorage,
) -> None:
    await _joined(chat, db, organization)
    before = len(bot.sent)
    assert await _upload(client) == 200
    saved, question = [out.text for _, out in bot.sent[before:]]
    assert saved == copy.photo_first_saved(1) and "2/5" in question


@pytest.mark.parametrize(
    ("init_data", "status"),
    [("", 401), (_init_data(token="999:another-bot"), 401)],
)
async def test_upload_without_valid_telegram_data_is_refused(
    client: AsyncClient,
    db: AsyncSession,
    media_store: MemoryStorage,
    init_data: str,
    status: int,
) -> None:
    assert await _upload(client, init_data=init_data) == status
    assert media_store.objects == {}
    assert await _photos(db) == []


async def test_stranger_upload_stores_nothing(
    client: AsyncClient, db: AsyncSession, bot: FakeTelegram, media_store: MemoryStorage
) -> None:
    response = await client.post(URL, content=JPEG, headers={"X-Telegram-Init-Data": _init_data()})
    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "camera_no_topic"
    assert media_store.objects == {} and await _photos(db) == []
    assert bot.sent == []


async def test_not_a_photo_or_too_large_is_refused_on_the_page(
    chat: PhotoChat,  # noqa: F811
    client: AsyncClient,
    db: AsyncSession,
    organization: Workspace,
    bot: FakeTelegram,
    media_store: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _joined(chat, db, organization)
    await _to_photo_question(chat)
    before = len(bot.sent)
    assert await _upload(client, b"<html>not a photo</html>") == 415
    monkeypatch.setattr(settings, "media_max_bytes", 100)
    assert await _upload(client) == 413
    # Refused on the page, so nothing reaches the chat or the report.
    assert media_store.objects == {} and await _photos(db) == []
    assert len(bot.sent) == before


async def test_camera_off_without_a_bot(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "telegram_bot_token", "")
    assert await _upload(client) == 404
