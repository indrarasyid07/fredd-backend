"""Checks on a schedule (fitur umum Fase 4): a worker or subject without a report for longer than
the structure's interval opens one missed_check finding; a new report resets the clock."""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.auth.models import User
from app.modules.extension_workers.models import ExtensionWorker, FormAssignment
from app.modules.findings import checks
from app.modules.findings.models import Finding
from app.modules.forms import service as forms
from app.modules.forms.schemas import FormSettings
from app.modules.reports import service as reports
from app.modules.subjects.models import Subject
from app.modules.workspaces.models import Workspace
from tests.api.v1.subjects.test_subjects import DEFINITION


async def _form(db: AsyncSession, workspace: Workspace, user: User, scope: str):  # noqa: ANN202
    form = await forms.create_form(
        db, workspace.id, None, "Kunjungan Pasien", DEFINITION,
        settings=FormSettings(check_every_hours=24, check_scope=scope),  # type: ignore[arg-type]
    )  # fmt: skip
    return await forms.publish_form(db, workspace.id, user.id, form.id)


async def _missed(db: AsyncSession) -> list[Finding]:
    rows = await db.scalars(
        select(Finding).where(Finding.source == "missed_check").order_by(Finding.created_at)
    )
    return list(rows)


async def test_worker_without_reports_opens_one_finding_until_a_report(
    db: AsyncSession, organization: Workspace, user: User
) -> None:
    form = await _form(db, organization, user, "worker")
    worker = ExtensionWorker(
        workspace_id=organization.id, name="Perawat Sari", telegram_user_id="5"
    )
    db.add(worker)
    await db.flush()
    now = now_utc()
    db.add(
        FormAssignment(
            workspace_id=organization.id, extension_worker_id=worker.id, form_id=form.id,
            created_at=now - timedelta(hours=30),
        )
    )  # fmt: skip
    await db.flush()

    assert await checks.open_missed_checks(db, now) == 1
    (finding,) = await _missed(db)
    assert finding.extension_worker_id == worker.id and finding.form_id == form.id
    assert finding.title.startswith("Pemeriksaan terlewat: Perawat Sari belum melapor")
    assert await checks.open_missed_checks(db, now + timedelta(hours=1)) == 0  # once per lapse

    await reports.create_report(
        db, workspace_id=organization.id, form_id=form.id,
        form_version_id=form.current_version_id, definition=DEFINITION,  # type: ignore[arg-type]
        extension_worker_id=worker.id, conversation_id=None,
        answers={"pasien": "Mochi", "berat": "4"}, received_at=now + timedelta(hours=2),
    )  # fmt: skip
    assert await checks.open_missed_checks(db, now + timedelta(hours=20)) == 0  # on time
    assert await checks.open_missed_checks(db, now + timedelta(hours=27)) == 1  # late again


async def test_subject_scope_names_the_subject(
    db: AsyncSession, organization: Workspace, user: User
) -> None:
    form = await _form(db, organization, user, "subject")
    now = now_utc()
    mochi = Subject(
        workspace_id=organization.id, kind="pasien", code="Mochi", name="Mochi",
        created_at=now - timedelta(hours=48),
    )  # fmt: skip
    db.add(mochi)
    await db.flush()
    assert await checks.open_missed_checks(db, now) == 1
    (finding,) = await _missed(db)
    assert finding.subject_id == mochi.id and finding.form_id == form.id
    assert "Mochi belum dilaporkan" in finding.title
