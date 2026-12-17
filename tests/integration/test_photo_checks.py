"""The photo check job (roadmap 12.7) for any kind of structure: the Voice Lab's sample photo is
checked with the form's description and the reported numbers, never its free text."""

import json
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai import vision
from app.modules.ai.models import AiCall
from app.modules.auth.models import User
from app.modules.extension_workers.models import ExtensionWorker
from app.modules.forms import service as forms
from app.modules.forms.models import FormVersion
from app.modules.forms.schemas import FormDefinition
from app.modules.reports import photo_checks
from app.modules.reports import service as reports
from app.modules.reports.models import Report, ReportPhoto
from app.modules.workspaces.models import Workspace
from scripts import demo_structures
from tests.conftest import MemoryStorage

FIXTURE = json.loads(
    (demo_structures.FIXTURES / "demo" / "structures.json").read_text(encoding="utf-8")
)
LAB = next(s for s in FIXTURE["structures"] if s["settings"]["input_mode"] == "voice")
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60


class FakeChecker:
    name = "fake"

    def __init__(self) -> None:
        self.contexts: list[vision.PhotoContext] = []

    async def check(self, image: bytes, content_type: str, context: vision.PhotoContext) -> str:
        self.contexts.append(context)
        return "Perlu dicek (berbeda dengan laporan): layar alat menunjukkan pH 7,4."


async def _lab_report(
    db: AsyncSession, organization: Workspace, user: User, media_store: MemoryStorage
) -> Report:
    definition = FormDefinition.model_validate(LAB["definition"])
    form = await forms.create_form(
        db, organization.id, user.id, LAB["name"], definition, description=LAB["description"]
    )
    await forms.publish_form(db, organization.id, user.id, form.id)  # checks need a published one
    version = await db.scalar(select(FormVersion).where(FormVersion.form_id == form.id))
    worker = ExtensionWorker(workspace_id=organization.id, name="Budi", telegram_user_id="1")
    db.add(worker)
    await db.flush()
    assert version is not None
    key = f"workspaces/{organization.id}/messages/sample.jpg"
    await media_store.put(key, JPEG, "image/jpeg")
    report = await reports.create_report(
        db,
        workspace_id=organization.id,
        form_id=form.id,
        form_version_id=version.id,
        definition=definition,
        extension_worker_id=worker.id,
        conversation_id=None,
        answers={"nomor_sampel": "S-2041", "ph": "6.8", "suhu": "25", "foto_sampel": [key]},
    )
    return report


async def test_lab_photo_is_checked_against_the_reported_values(
    db: AsyncSession,
    organization: Workspace,
    user: User,
    media_store: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = await _lab_report(db, organization, user, media_store)
    checker = FakeChecker()
    monkeypatch.setattr(vision, "override", checker)

    assert await photo_checks.check_report_photos(db, organization.id, report.id) == 1

    (context,) = checker.contexts
    assert context.form_name == LAB["name"]
    assert context.form_description == LAB["description"]
    assert context.field_label == "Foto sampel"
    assert list(context.answers) == ["pH: 6,8", "Suhu: 25 °C"]  # no free text (sample, names)
    photo = await db.scalar(select(ReportPhoto))
    assert photo is not None and photo.ai_note is not None and "7,4" in photo.ai_note


class _Completions:
    async def create(self, **kwargs: Any) -> Any:
        content = json.dumps({"issue": "mismatch", "note": "layar alat menunjukkan pH 7,4."})
        message = SimpleNamespace(content=content, refusal=None)
        usage = SimpleNamespace(prompt_tokens=400, completion_tokens=30, prompt_tokens_details=None)
        return SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="stop", message=message)], usage=usage
        )


async def test_the_check_is_saved_in_the_ai_call_log_for_its_report(
    db: AsyncSession,
    organization: Workspace,
    user: User,
    media_store: MemoryStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = await _lab_report(db, organization, user, media_store)
    client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    checker = vision.OpenAIPhotoChecker(client, "gpt-5.4-mini")  # type: ignore[arg-type]
    monkeypatch.setattr(vision, "override", checker)

    assert await photo_checks.check_report_photos(db, organization.id, report.id) == 1

    call = await db.scalar(select(AiCall))
    assert call is not None
    assert (call.origin, call.job, call.status) == ("job", "photo_check", "ok")
    assert (call.report_id, call.conversation_id) == (report.id, None)
    assert call.cost_usd == Decimal("0.000435")  # 400 × 0.75 + 30 × 4.50, per million
