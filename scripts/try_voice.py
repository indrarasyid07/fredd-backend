"""Transcribe audio files exactly as the bot does: same provider, model and hint from .env.

    uv run python -m scripts.try_voice voice.ogg [more.m4a ...]

Telegram voice notes are .ogg; .mp3, .m4a and .wav work too. No database needed. Prints which
provider and model ran, then each transcript, or the error the bot would have logged.
"""

import asyncio
import sys
import time
from pathlib import Path

from app.core.config import settings
from app.modules.ai import speech

CONTENT_TYPES = {
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
}


async def main(paths: list[Path]) -> int:
    endpoint = settings.stt_base_url or settings.openai_base_url or "api.openai.com"
    print(f"STT_PROVIDER={settings.stt_provider}  STT_MODEL={settings.stt_model}  ({endpoint})")
    if not speech.transcribes_every_voice_note():
        print(
            "Voice notes are NOT transcribed outside Voice Lab topics with these settings: "
            "set STT_PROVIDER=openai and OPENAI_API_KEY (or STT_API_KEY)."
        )
    try:
        stt = speech.get_speech_to_text()
    except speech.SpeechUnavailable:
        print("No speech provider: STT_PROVIDER=openai needs OPENAI_API_KEY or STT_API_KEY.")
        return 1
    failed = 0
    for path in paths:
        content_type = CONTENT_TYPES.get(path.suffix.lower(), "audio/ogg")
        started = time.monotonic()
        try:
            transcript = await stt.transcribe(path.read_bytes(), content_type)
        except Exception as exc:  # show whatever the provider said
            print(f"[{path.name}] FAILED: {type(exc).__name__}: {exc}")
            failed += 1
            continue
        took = time.monotonic() - started
        heard = transcript.text or "(no speech)"
        print(f"[{path.name}] {took:.1f}s via {transcript.provider}\n    {heard}")
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(asyncio.run(main([Path(a) for a in sys.argv[1:]])))
