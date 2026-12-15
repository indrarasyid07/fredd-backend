"""The in-chat camera page (a Telegram Mini App): one photo per request, as the raw JPEG body.

No session cookie: the page proves who it is with the `initData` Telegram signed for it
(`X-Telegram-Init-Data`). The page is served from the web app's origin, so the CSRF check passes
as for any other /api call.
"""

from typing import Annotated

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel

from app.api.deps import DB
from app.api.responses import ApiErrorResponse, ApiResponse, ok
from app.core.config import settings
from app.core.time import now_utc
from app.modules.channels import telegram_webapp
from app.modules.conversations import camera, errors, jobs

router = APIRouter()

_ERR = {"model": ApiErrorResponse}


class CameraPhotoOut(BaseModel):
    # The photo is stored; the bot answers in the chat (the report flow decides what it means).
    received: bool


async def _body(request: Request, limit: int) -> bytes:
    """The request body, refused as soon as it passes `limit` (never read whole into memory)."""
    if int(request.headers.get("content-length") or 0) > limit:
        raise errors.CameraPhotoTooLarge()
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > limit:
            raise errors.CameraPhotoTooLarge()
    return bytes(data)


@router.post(
    "/photos",
    response_model=ApiResponse[CameraPhotoOut],
    responses={401: _ERR, 404: _ERR, 409: _ERR, 413: _ERR, 415: _ERR, 429: _ERR, 503: _ERR},
)
async def upload_photo(
    request: Request,
    db: DB,
    init_data: Annotated[str, Header(alias="X-Telegram-Init-Data")] = "",
):
    if not settings.telegram_bot_token or not settings.telegram_camera_url:
        raise errors.CameraUnavailable()
    user = telegram_webapp.verify(init_data, settings.telegram_bot_token, now_utc())
    if user is None:
        raise errors.CameraNotFromTelegram()
    data = await _body(request, settings.media_max_bytes)
    received = await camera.receive_photo(db, user, data)
    await jobs.process_chat_job.kiq(str(received.channel_id), received.chat_id)
    return ok(CameraPhotoOut(received=True))
