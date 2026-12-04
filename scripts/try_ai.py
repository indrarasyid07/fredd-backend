"""Smoke test for the AI settings in .env: one real call per job, no database needed.

    uv run python -m scripts.try_ai                     # chat only
    uv run python -m scripts.try_ai photo.jpg           # chat + both photo models
    uv run python -m scripts.try_ai photo.jpg voice.ogg # everything

Each call uses the same strict JSON schema format the bot sends, so a model that passes here
accepts the bot's requests. Free OpenRouter models allow 50 requests a day: a full run uses 3.
"""

import asyncio
import base64
import mimetypes
import sys
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.modules.ai import openai_client

CHAT_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": ["number", "null"]}},
    "required": ["answer"],
    "additionalProperties": False,
}
PHOTO_SCHEMA = {
    "type": "object",
    "properties": {"description": {"type": "string"}, "readable": {"type": "boolean"}},
    "required": ["description", "readable"],
    "additionalProperties": False,
}


async def ask(label: str, model: str, content: Any, schema: dict[str, Any]) -> None:
    client = openai_client.get_client()
    if client is None:
        print(f"[{label}] skipped: OPENAI_API_KEY is empty")
        return
    try:
        response = await client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": content}],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "reply", "schema": schema, "strict": True},
            },
            max_completion_tokens=4096,
        )
    except Exception as exc:  # a smoke test: show whatever went wrong
        print(f"[{label}] FAILED on {model}: {exc}")
        return
    usage = response.usage
    tokens = f"{usage.prompt_tokens} in / {usage.completion_tokens} out" if usage else "?"
    print(f"[{label}] {model} ({tokens})\n    {response.choices[0].message.content}")


async def main(
    photo: Path | None, photo_bytes: bytes, voice: Path | None, voice_bytes: bytes
) -> None:
    await ask(
        "chat",
        settings.llm_model,
        'Pertanyaan: "Luas lahan (hektar)". Petani menjawab: "kira2 setengah hektar lah pak". '
        "Isi answer dengan angkanya, atau null kalau tidak jelas.",
        CHAT_SCHEMA,
    )

    if photo is not None:
        mime = mimetypes.guess_type(photo.name)[0] or "image/jpeg"
        url = f"data:{mime};base64,{base64.b64encode(photo_bytes).decode()}"
        jobs = {
            "receipt photo": (settings.llm_photo_model or settings.llm_model, "high"),
            "photo check": (settings.llm_photo_check_model or settings.llm_model, "low"),
        }
        for label, (model, detail) in jobs.items():
            content = [
                {
                    "type": "text",
                    "text": "Jelaskan isi foto ini dalam satu kalimat, termasuk angka yang "
                    "terlihat. readable = false kalau foto buram atau gelap.",
                },
                {"type": "image_url", "image_url": {"url": url, "detail": detail}},
            ]
            await ask(label, model, content, PHOTO_SCHEMA)

    if voice is not None:
        client = openai_client.get_stt_client()
        if client is None:
            print("[voice] skipped: no STT_API_KEY or OPENAI_API_KEY")
            return
        try:
            result = await client.audio.transcriptions.create(
                model=settings.stt_model,
                file=(voice.name, voice_bytes),
                language="id",
            )
        except Exception as exc:
            print(f"[voice] FAILED on {settings.stt_model}: {exc}")
            return
        print(f"[voice] {settings.stt_model}\n    {result.text.strip()}")


_photo = Path(sys.argv[1]) if len(sys.argv) > 1 else None
_voice = Path(sys.argv[2]) if len(sys.argv) > 2 else None
asyncio.run(
    main(
        _photo,
        _photo.read_bytes() if _photo else b"",
        _voice,
        _voice.read_bytes() if _voice else b"",
    )
)
