"""Creating field reports (roadmap 4.0, antarmuka 3 in TEAM-WORKFLOW.md).

The conversation engine calls `create_report` when a worker confirms the summary, in the same
transaction that marks the conversation `submitted` (this function flushes, the caller commits).
Every filter column is copied from the answers here, once, so the dashboard reads plain columns:
condition and area from the fields with that role, the point from the first location answer,
the region from the point, and the 50 m plot key for "unique plots".
"""

import asyncio
import hashlib
import math
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import images
from app.core.config import settings
from app.core.pagination import InvalidCursor
from app.core.security import verify_password
from app.core.storage import get_storage
from app.core.time import now_utc
from app.modules.ai import extraction
from app.modules.ai.extraction import CONFIDENT
from app.modules.audit import service as audit
from app.modules.events import service as events
from app.modules.findings import service as findings
from app.modules.forms import calc
from app.modules.forms import service as forms
from app.modules.forms.constants import CONDITION_VALUES
from app.modules.forms.schemas import ApprovalStep, FieldDefinition, FormDefinition
from app.modules.reference_data import service as reference_data
from app.modules.reports import duplicates, exports, repository
from app.modules.reports.errors import (
    ApprovalNotSet,
    ApprovalRequired,
    ExportTooLarge,
    FieldNotCorrectable,
    FindingsOpen,
    HumanFieldsMissing,
    InvalidCorrection,
    NotYourStep,
    PasswordNotSet,
    ReportAlreadyRejected,
    ReportAlreadyVerified,
    ReportNotFound,
    ReportSigned,
    WrongPassword,
)
from app.modules.reports.models import (
    Report,
    ReportApproval,
    ReportCorrection,
    ReportPhoto,
    ReportValue,
)
from app.modules.reports.schemas import (
    ApprovalSignerOut,
    ApprovalStepOut,
    ApprovePassingOut,
    ApprovePassingRequest,
    CorrectValueRequest,
    DuplicateOfOut,
    NamedRef,
    ReportApprovalOut,
    ReportCorrectionOut,
    ReportDetailOut,
    ReportFieldOut,
    ReportFormOut,
    ReportListItemOut,
    ReportLocationOut,
    ReportPhotoOut,
    ReportReviewOut,
    ReportVerificationOut,
    ReportVoiceOut,
    ReviewSummaryOut,
    SignReportRequest,
    VoiceFieldOut,
    VoiceSummaryOut,
)
from app.modules.subjects import service as subjects
from app.modules.subjects.schemas import SubjectRef
from app.modules.webhooks import delivery as webhooks

# "Titik lahan": a point rounded to a 50 m grid, per worker and structure (dashboard.md).
PLOT_GRID_METERS = 50
_METERS_PER_DEGREE = 111_320
_PHOTO_TYPES = ("photo",)


def report_code(period: str, number: int) -> str:
    """LP-YYMM-NNNN; past 9999 in a month the number simply grows (LP-2611-10000)."""
    return f"LP-{period}-{number:04d}"


async def create_report(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    form_id: uuid.UUID,
    form_version_id: uuid.UUID,
    definition: FormDefinition,
    extension_worker_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    answers: dict[str, Any],
    needs_review: bool = False,
    review_reasons: list[str] | tuple[str, ...] = (),
    received_at: datetime | None = None,
    voice: dict[str, Any] | None = None,
    files: dict[str, dict[str, Any]] | None = None,
) -> Report:
    """`files`: what the chat stored about each photo, by storage key (blur score, thumbnail)."""
    received = received_at or now_utc()
    tz = await repository.get_timezone(db, workspace_id)
    period = received.astimezone(tz).strftime("%y%m")
    number = await repository.take_code_number(db, workspace_id, period)

    point = _first_point(definition, answers)
    region_id = None
    if point is not None:
        path = await reference_data.locate(db, lat=point[0], lng=point[1])
        region = path.district or path.regency
        region_id = region.id if region else None
    subject_id = await _subject_id(db, workspace_id, definition, answers)

    report = Report(
        workspace_id=workspace_id,
        code=report_code(period, number),
        form_id=form_id,
        form_version_id=form_version_id,
        extension_worker_id=extension_worker_id,
        conversation_id=conversation_id,
        answers=answers,
        latitude=point[0] if point else None,
        longitude=point[1] if point else None,
        accuracy_m=point[2] if point else None,
        region_id=region_id,
        subject_id=subject_id,
        condition=_condition(definition, answers),
        area_ha=_area(definition, answers),
        plot_key=plot_key(point[0], point[1], extension_worker_id, form_id) if point else None,
        complete=is_complete(definition, answers),
        needs_review=needs_review,
        review_reasons=list(review_reasons),
        review_status="needs_review" if needs_review else "auto_approved",
        received_at=received,
        voice=voice,
    )
    db.add(report)
    await db.flush()
    flagged = calc.out_of_spec(definition, answers)
    if flagged:
        await findings.open_out_of_spec(
            db,
            workspace_id,
            report_id=report.id,
            subject_id=subject_id,
            items=[(key, _spec_title(definition, key, answers)) for key in flagged],
        )
    photos: list[ReportPhoto] = []
    for f in definition.fields:
        if f.type in _PHOTO_TYPES:
            for position, ref in enumerate(answers.get(f.key) or []):
                if isinstance(ref, str) and ref:
                    stored = (files or {}).get(ref, {})
                    fingerprint = stored.get("photo_hash")
                    photos.append(
                        ReportPhoto(
                            report_id=report.id,
                            field_key=f.key,
                            position=position,
                            object_key=ref,
                            blur_score=stored.get("blur_score"),
                            thumb_key=stored.get("thumb_key"),
                            photo_hash=duplicates.to_signed(fingerprint) if fingerprint else None,
                        )
                    )
    db.add_all(photos)
    db.add_all(_values(report, definition, answers))
    await db.flush()
    await duplicates.flag(db, report, photos)
    events.emit(db, workspace_id, "report.created", {
        "id": report.id, "code": report.code, "form_id": form_id, "region_id": region_id,
        "condition": report.condition, "lat": report.latitude, "lng": report.longitude,
        "received_at": received, "needs_review": report.needs_review,
    })  # fmt: skip
    events.emit(db, workspace_id, "worker.activity", {
        "worker_id": extension_worker_id, "last_report_at": received,
    })  # fmt: skip
    return report


def _updated(db: AsyncSession, report: Report) -> None:
    """Tell dashboards a report's review changed (roadmap 6.1)."""
    events.emit(db, report.workspace_id, "report.updated", {
        "id": report.id, "needs_review": report.needs_review, "status": report.review_status,
    })  # fmt: skip


def _values(
    report: Report, definition: FormDefinition, answers: dict[str, Any]
) -> list[ReportValue]:
    """Every choice and number answer as a row for dashboard widgets (D17). Values that do not
    read as their type (a typo stored by an older engine) are left out, never guessed."""
    rows: list[ReportValue] = []

    def row(key: str, *, choice: str | None = None, number: Decimal | None = None) -> None:
        rows.append(
            ReportValue(
                workspace_id=report.workspace_id,
                report_id=report.id,
                form_id=report.form_id,
                field_key=key,
                choice=choice,
                number=number,
                received_at=report.received_at,
            )
        )

    for f in definition.fields:
        value = answers.get(f.key)
        if value is None:
            continue
        if f.type == "single_choice" and isinstance(value, str):
            row(f.key, choice=value)
        elif f.type == "multi_choice" and isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    row(f.key, choice=item)
        elif f.type == "number":
            try:
                number = Decimal(str(value))
            except InvalidOperation:
                continue
            if number.is_finite():
                row(f.key, number=number)
    return rows


def _answered(value: Any) -> bool:
    return value not in (None, "", [], {})


async def _subject_id(
    db: AsyncSession, workspace_id: uuid.UUID, definition: FormDefinition, answers: dict[str, Any]
) -> uuid.UUID | None:
    """The subject the structure's subject field names (made when new), or None."""
    f = definition.field_with_role("subject")
    said = answers.get(f.key) if f is not None else None
    if f is None or not f.subject_kind or not isinstance(said, str):
        return None
    subject = await subjects.resolve(db, workspace_id, f.subject_kind, said)
    return subject.id if subject else None


def _subject(row: repository.ReportRow) -> SubjectRef | None:
    if row.report.subject_id is None or row.subject_code is None:
        return None
    return SubjectRef(
        id=row.report.subject_id,
        kind=row.subject_kind or "",
        code=row.subject_code,
        name=row.subject_name or row.subject_code,
    )


def is_complete(definition: FormDefinition, answers: dict[str, Any]) -> bool:
    """Every required field has an answer (skipped optional fields do not count against it)."""
    return all(
        _answered(answers.get(f.key)) for f in definition.fields if f.required and not f.formula
    )


def _role(definition: FormDefinition, role: str, answers: dict[str, Any]) -> Any:
    field: FieldDefinition | None = definition.field_with_role(role)
    return answers.get(field.key) if field else None


def _condition(definition: FormDefinition, answers: dict[str, Any]) -> str | None:
    value = _role(definition, "condition", answers)
    return value if value in CONDITION_VALUES else None


def _area(definition: FormDefinition, answers: dict[str, Any]) -> Decimal | None:
    value = _role(definition, "area", answers)
    if value is None:
        return None
    try:
        area = Decimal(str(value))
    except InvalidOperation:
        return None
    return area if area.is_finite() and area >= 0 else None


def _first_point(
    definition: FormDefinition, answers: dict[str, Any]
) -> tuple[float, float, float | None] | None:
    """The first location answer that is a GPS point ({lat, lng, accuracy_m}); a typed place
    name ({name}) has no point."""
    for f in definition.fields:
        if f.type != "location":
            continue
        value = answers.get(f.key)
        if not isinstance(value, dict):
            continue
        try:
            lat, lng = float(value["lat"]), float(value["lng"])
        except KeyError, TypeError, ValueError:
            continue
        if -90 <= lat <= 90 and -180 <= lng <= 180:
            accuracy = value.get("accuracy_m")
            return lat, lng, float(accuracy) if isinstance(accuracy, int | float) else None
    return None


def plot_key(lat: float, lng: float, worker_id: uuid.UUID, form_id: uuid.UUID) -> str:
    """Same 50 m cell, same worker and structure → same key."""
    step_lat = PLOT_GRID_METERS / _METERS_PER_DEGREE
    step_lng = PLOT_GRID_METERS / (_METERS_PER_DEGREE * max(math.cos(math.radians(lat)), 0.01))
    cell = f"{math.floor(lat / step_lat)}:{math.floor(lng / step_lng)}"
    return hashlib.sha256(f"{worker_id}:{form_id}:{cell}".encode()).hexdigest()[:32]


# --- Reading (roadmap 4.3) ----------------------------------------------------------------------

_CONDITION_LABELS = {"healthy": "Sehat", "attention": "Perlu perhatian", "infected": "Terserang"}
_MEDIA_WORDS = {
    "photo": "foto",
    "video": "video",
    "voice": "pesan suara",
    "document": "berkas",
    "signature": "tanda tangan",
}
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")
SKIPPED = "Dilewati"


async def list_reports(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    form_id: uuid.UUID | None = None,
    extension_worker_id: uuid.UUID | None = None,
    region_id: uuid.UUID | None = None,
    conditions: list[str] | None = None,
    needs_review: bool | None = None,
    verified: bool | None = None,
    voice: bool | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    after: list[str] | None = None,
    limit: int = 20,
    q: str | None = None,
    review_statuses: list[str] | None = None,
    subject_id: uuid.UUID | None = None,
) -> tuple[list[ReportListItemOut], list[str] | None]:
    """A page of reports (newest first) and the next cursor's values (None on the last page)."""
    rows = await repository.list_reports(
        db,
        workspace_id,
        form_id=form_id,
        extension_worker_id=extension_worker_id,
        region_id=region_id,
        conditions=conditions,
        needs_review=needs_review,
        verified=verified,
        voice=voice,
        since=since,
        until=until,
        after=_parse_after(after),
        limit=limit,
        q=q.strip() if q and q.strip() else None,
        review_statuses=review_statuses,
        subject_id=subject_id,
    )
    page = rows[:limit]
    more = None
    if len(rows) > limit:
        last = page[-1].report
        more = [last.received_at.isoformat(), str(last.id)]
    reasons = await _first_reasons(db, workspace_id, [r.report for r in page])
    return [_list_item(r, reasons.get(r.report.id)) for r in page], more


async def _first_reasons(
    db: AsyncSession, workspace_id: uuid.UUID, reports: list[Report]
) -> dict[uuid.UUID, str]:
    """The first review reason of each report, worded with its own structure version."""
    waiting = [r for r in reports if r.review_reasons]
    definitions: dict[uuid.UUID, FormDefinition] = {}
    for version_id in {r.form_version_id for r in waiting}:
        version = await forms.get_version_definition(
            db, workspace_id, version_id, published_only=False
        )
        definitions[version_id] = version.definition
    return {r.id: _reason(definitions[r.form_version_id], r.review_reasons[0]) for r in waiting}


async def get_report_detail(
    db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID
) -> ReportDetailOut:
    row = await repository.get_report_row(db, workspace_id, report_id)
    if row is None:
        raise ReportNotFound()
    report = row.report
    # The version the report was made with: an old report keeps its old labels and order.
    version = await forms.get_version_definition(
        db, workspace_id, report.form_version_id, published_only=False
    )
    definition = version.definition
    location = None
    if report.latitude is not None and report.longitude is not None:
        location = ReportLocationOut(
            lat=report.latitude, lng=report.longitude, accuracy_m=report.accuracy_m
        )
    return ReportDetailOut(
        id=report.id,
        code=report.code,
        form=ReportFormOut(id=report.form_id, name=row.form_name, version=version.version),
        worker=NamedRef(id=report.extension_worker_id, name=row.worker_name),
        channel=_channel(row),
        received_at=report.received_at,
        location=location,
        region=_region(row),
        subject=_subject(row),
        condition=report.condition,  # type: ignore[arg-type]  # checked by the table
        area_ha=float(report.area_ha) if report.area_ha is not None else None,
        complete=report.complete,
        findings=await findings.briefs_for_report(db, workspace_id, report.id),
        approval=await _approval(db, report),
        fields=_fields(definition, report.answers),
        photos=await _photos(db, report.id),
        review=await _review(db, report, definition),
        voice=await _voice(report.voice, definition),
        verification=await _verification(db, report),
        corrections=await _corrections(db, report.id, definition),
    )


def _parse_after(after: list[str] | None) -> tuple[datetime, uuid.UUID] | None:
    if after is None:
        return None
    try:
        return datetime.fromisoformat(after[0]), uuid.UUID(after[1])
    except ValueError:
        raise InvalidCursor() from None


def _channel(row: repository.ReportRow) -> Literal["telegram", "whatsapp"]:
    return "telegram" if row.telegram_user_id else "whatsapp"


def _region(row: repository.ReportRow) -> NamedRef | None:
    region_id = row.report.region_id
    if region_id is None or row.region_name is None:
        return None
    return NamedRef(id=region_id, name=row.region_name)


def _list_item(row: repository.ReportRow, reason: str | None = None) -> ReportListItemOut:
    report = row.report
    return ReportListItemOut(
        id=report.id,
        code=report.code,
        form=NamedRef(id=report.form_id, name=row.form_name),
        worker=NamedRef(id=report.extension_worker_id, name=row.worker_name),
        channel=_channel(row),
        region=_region(row),
        condition=report.condition,  # type: ignore[arg-type]  # checked by the table
        area_ha=float(report.area_ha) if report.area_ha is not None else None,
        photo_count=row.photo_count,
        needs_review=report.needs_review,
        review_status=report.review_status,  # type: ignore[arg-type]  # checked by the table
        review_reason=reason,
        complete=report.complete,
        received_at=report.received_at,
        transcript=(report.voice or {}).get("transcript"),
        verified=report.verified_at is not None,
        subject=_subject(row),
    )


async def _voice(voice: dict[str, Any] | None, definition: FormDefinition) -> ReportVoiceOut | None:
    """The voice note behind a report, with a short-lived link to the recording and, per field
    in the version's order, the words heard and the confidence."""
    if not voice or not voice.get("transcript"):
        return None
    seconds = settings.storage_presign_expiry_seconds
    audio = voice.get("audio")
    url = await get_storage().signed_url(audio, seconds) if audio else None
    heard: dict[str, str] = voice.get("heard") or {}
    confidence: dict[str, float] = voice.get("confidence") or {}
    fields = [
        VoiceFieldOut(
            key=f.key,
            label=f.label,
            heard=heard[f.key],
            confidence=float(confidence.get(f.key, 0)),
            confident=float(confidence.get(f.key, 0)) >= CONFIDENT,
        )
        for f in definition.fields
        if f.key in heard
    ]
    return ReportVoiceOut(
        transcript=str(voice["transcript"]),
        audio_url=url,
        audio_expires_at=now_utc() + timedelta(seconds=seconds) if url else None,
        fields=fields,
    )


async def _photos(db: AsyncSession, report_id: uuid.UUID) -> list[ReportPhotoOut]:
    """Each photo with a short-lived signed link. A photo still kept as a Telegram reference
    (its copy failed) has no link yet."""
    seconds = settings.storage_presign_expiry_seconds
    storage = get_storage()
    out: list[ReportPhotoOut] = []
    photos = await repository.list_photos(db, report_id)
    earlier = await repository.photo_reports(
        db, [p.duplicate_of_id for p in photos if p.duplicate_of_id is not None]
    )
    for photo in photos:
        url = thumb_url = None
        if not photo.object_key.startswith("telegram:"):
            url = await storage.signed_url(photo.object_key, seconds)
        if photo.thumb_key:
            thumb_url = await storage.signed_url(photo.thumb_key, seconds)
        threshold = settings.photo_blur_threshold
        out.append(
            ReportPhotoOut(
                id=photo.id,
                field_key=photo.field_key,
                position=photo.position,
                url=url,
                thumb_url=thumb_url,
                blurry=photo.blur_score is not None and photo.blur_score < threshold,
                expires_at=now_utc() + timedelta(seconds=seconds) if url else None,
                ai_note=photo.ai_note,
                duplicate_of=_duplicate_of(earlier, photo.duplicate_of_id),
            )
        )
    return out


def _duplicate_of(
    earlier: dict[uuid.UUID, tuple[uuid.UUID, str]], photo_id: uuid.UUID | None
) -> DuplicateOfOut | None:
    found = earlier.get(photo_id) if photo_id is not None else None
    return DuplicateOfOut(report_id=found[0], code=found[1]) if found else None


def _fields(definition: FormDefinition, answers: dict[str, Any]) -> list[ReportFieldOut]:
    flagged = calc.out_of_spec(definition, answers)
    return [
        ReportFieldOut(
            key=f.key,
            label=f.label,
            type=f.type,
            value=answers.get(f.key),
            display=display(f, answers.get(f.key)),
            unit=f.unit,
            out_of_spec=f.key in flagged,
            spec=_spec_text(f, answers),
            computed=bool(f.formula),
            human_only=f.human_only,
        )
        for f in definition.fields
    ]


def _spec_title(definition: FormDefinition, key: str, answers: dict[str, Any]) -> str:
    """ "Suhu 39,4 °C di luar batas 38,1–39,2 °C": the title of the finding it opens."""
    f = definition.field(key)
    if f is None:
        return key
    limits = _spec_text(f, answers) or ""
    return f"{f.label} {display(f, answers.get(key))} di luar batas {limits}".strip()


def _spec_text(f: FieldDefinition, answers: dict[str, Any]) -> str | None:
    if f.type != "number":
        return None
    low, high = calc.spec_range(f, answers)
    u = f" {f.unit}" if f.unit else ""
    if low is not None and high is not None:
        return f"{_number(low)}–{_number(high)}{u}"
    if low is not None:
        return f"minimal {_number(low)}{u}"
    if high is not None:
        return f"maksimal {_number(high)}{u}"
    return None


def display(f: FieldDefinition, value: Any) -> str:
    """An answer as it reads in Indonesian."""
    if not _answered(value):
        return SKIPPED
    if f.type == "number":
        text = _number(value)
        return f"{text} {f.unit}" if f.unit else text
    if f.type in ("single_choice", "multi_choice"):
        values = value if isinstance(value, list) else [value]
        return ", ".join(_option_label(f, v) for v in values)
    if f.type == "datetime":
        return _date(str(value))
    if f.type == "location":
        return _place(value)
    if f.type in _MEDIA_WORDS:
        count = len(value) if isinstance(value, list) else 1
        return f"{count} {_MEDIA_WORDS[f.type]}"
    return str(value)


def _number(value: Any) -> str:
    try:
        number = Decimal(str(value)).normalize()
    except InvalidOperation:
        return str(value)
    return f"{number:f}".replace(".", ",")


def _option_label(f: FieldDefinition, value: Any) -> str:
    for option in f.options:
        if option.value == value:
            return option.label
    return _CONDITION_LABELS.get(str(value), str(value))


def _date(value: str) -> str:
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        return value
    text = f"{when.day} {_MONTHS[when.month - 1]} {when.year}"
    if "T" in value:
        text += f", {when:%H.%M}"
    return text


def _place(value: Any) -> str:
    if not isinstance(value, dict):
        return str(value)
    if value.get("name"):
        return str(value["name"])
    try:
        text = f"{float(value['lat']):.5f}, {float(value['lng']):.5f}"
    except KeyError, TypeError, ValueError:
        return str(value)
    accuracy = value.get("accuracy_m")
    return f"{text} (akurasi {round(float(accuracy))} m)" if accuracy else text


def _reason(definition: FormDefinition, reason: str) -> str:
    """Why a report waits for review: "review_above:<field>", "out_of_spec:<field>",
    "human_only:<field>", "duplicate_photo:<earlier report code>" or "rule:<index>"."""
    kind, _, ref = reason.partition(":")
    if kind == "review_above" and (f := definition.field(ref)) and f.review_above is not None:
        limit = _number(f.review_above)
        return f"{f.label} di atas {limit} {f.unit}" if f.unit else f"{f.label} di atas {limit}"
    if kind == "out_of_spec" and (f := definition.field(ref)):
        return f"{f.label} di luar batas spesifikasi"
    if kind == "human_only" and (f := definition.field(ref)):
        return f"{f.label} menunggu diisi petugas"
    if kind == duplicates.REASON and ref:
        return f"Foto sama dengan laporan {ref}"
    if kind == "rule" and ref.isdigit() and int(ref) < len(definition.rules):
        rule = definition.rules[int(ref)]
        f = definition.field(rule.if_.field)
        if f is not None:
            return f"Aturan: {f.label} = {display(f, rule.if_.equals)}"
    return "Perlu ditinjau"


# --- Corrections and verification (roadmap 12.5) -------------------------------------------------

_CORRECTABLE = ("short_text", "long_text", "number", "single_choice", "multi_choice", "datetime")


async def correct_value(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    report_id: uuid.UUID,
    user_id: uuid.UUID,
    request: CorrectValueRequest,
) -> ReportDetailOut:
    """A supervisor replaces one value (reason required). The typed value is read like a spoken
    one; the filter columns and dashboard values follow the new answers."""
    report = await repository.get_report_for_update(db, workspace_id, report_id)
    if report is None:
        raise ReportNotFound()
    _ensure_open(report)
    version = await forms.get_version_definition(
        db, workspace_id, report.form_version_id, published_only=False
    )
    definition = version.definition
    f = definition.field(request.field_key)
    if f is None or f.type not in _CORRECTABLE or f.formula:
        raise FieldNotCorrectable(field="field_key")
    if await repository.list_approvals(db, report.id):
        raise ReportSigned()
    read = extraction.read_value(f, request.value)
    if read is None or read.value is None:
        doubt = read.doubt if read is not None else None
        raise InvalidCorrection(f"{doubt}." if doubt else None, field="value")
    if read.doubt == "Satuan yang terdengar bukan " + (f.unit or ""):
        raise InvalidCorrection(f"Satuannya harus {f.unit}.", field="value")

    old = report.answers.get(f.key)
    # A new dict, so the JSONB change is saved; computed fields follow the corrected value.
    answers = calc.apply_formulas(definition, {**report.answers, f.key: read.value})
    report.answers = answers
    report.condition = _condition(definition, answers)
    report.area_ha = _area(definition, answers)
    report.complete = is_complete(definition, answers)
    if f.role == "subject":
        report.subject_id = await _subject_id(db, workspace_id, definition, answers)
    await repository.delete_values(db, report.id)
    db.add_all(_values(report, definition, answers))
    db.add(
        ReportCorrection(
            workspace_id=workspace_id,
            report_id=report.id,
            field_key=f.key,
            old_value=old,
            new_value=read.value,
            reason=request.reason.strip(),
            user_id=user_id,
        )
    )
    await audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=user_id,
        action="report.corrected",
        target=str(report.id),
        details={"field": f.key, "old": old, "new": read.value, "reason": request.reason.strip()},
    )
    _updated(db, report)
    await db.commit()
    return await get_report_detail(db, workspace_id, report_id)


async def verify_report(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    report_id: uuid.UUID,
    user_id: uuid.UUID,
    action: str = "report.verified",
) -> ReportDetailOut:
    """Voice Lab "Verifikasi" (12.5) and the review queue's "Setujui" (5.3) are the same step:
    the report is approved and its values are locked."""
    report = await repository.get_report_for_update(db, workspace_id, report_id)
    if report is None:
        raise ReportNotFound()
    _ensure_open(report)
    version = await forms.get_version_definition(
        db, workspace_id, report.form_version_id, published_only=False
    )
    if calc.missing_human(version.definition, report.answers):
        raise HumanFieldsMissing()
    if await findings.open_count_for_report(db, workspace_id, report.id):
        raise FindingsOpen()
    if _steps(await repository.form_settings(db, report.form_id)):
        raise ApprovalRequired()
    report.verified_at = now_utc()
    report.verified_by_user_id = user_id
    report.review_status = "approved"
    _updated(db, report)
    await webhooks.record(
        db, workspace_id, "report.verified", _verified_payload(report, version.definition)
    )
    await audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=user_id,
        action=action,
        target=str(report.id),
        details={"code": report.code},
    )
    await db.commit()
    return await get_report_detail(db, workspace_id, report_id)


def _verified_payload(report: Report, definition: FormDefinition) -> dict[str, Any]:
    """What a `report.verified` webhook carries: the report and its labelled values."""
    return {
        "report": {
            "id": str(report.id),
            "code": report.code,
            "form_id": str(report.form_id),
            "form_version_id": str(report.form_version_id),
            "subject_id": str(report.subject_id) if report.subject_id else None,
            "extension_worker_id": str(report.extension_worker_id),
            "received_at": report.received_at.isoformat(),
            "verified_at": report.verified_at.isoformat() if report.verified_at else None,
            "fields": [
                {"key": f.key, "label": f.label, "value": f.value, "display": f.display,
                 "unit": f.unit, "out_of_spec": f.out_of_spec}
                for f in _fields(definition, report.answers)
            ],
        }
    }  # fmt: skip


def _steps(settings: dict[str, Any]) -> list[ApprovalStep]:
    return [ApprovalStep.model_validate(x) for x in settings.get("approval_steps") or []]


async def _approval(db: AsyncSession, report: Report) -> ReportApprovalOut | None:
    steps = _steps(await repository.form_settings(db, report.form_id))
    if not steps:
        return None
    signed = {a.step_index: a for a in await repository.list_approvals(db, report.id)}
    ids = {u for st in steps for u in st.user_ids} | {
        a.user_id for a in signed.values() if a.user_id
    }
    names = await repository.user_names(db, ids)
    out: list[ApprovalStepOut] = []
    for i, st in enumerate(steps):
        a = signed.get(i)
        by = a.user_id if a else None
        out.append(
            ApprovalStepOut(
                index=i,
                name=st.name,
                signers=[ApprovalSignerOut(id=u, name=names.get(u, "–")) for u in st.user_ids],
                signed_by=ApprovalSignerOut(id=by, name=names.get(by, "–")) if by else None,
                signed_at=a.signed_at if a else None,
                comment=a.comment if a else None,
            )
        )
    current = next((i for i in range(len(steps)) if i not in signed), None)
    return ReportApprovalOut(steps=out, current=current)


async def sign_report(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    report_id: uuid.UUID,
    user_id: uuid.UUID,
    request: SignReportRequest,
) -> ReportDetailOut:
    """Sign the next step of the structure's approval chain with the signer's password
    (fitur umum Fase 5, B-XXX). The last signature verifies the report; values are locked from
    the first one."""
    report = await repository.get_report_for_update(db, workspace_id, report_id)
    if report is None:
        raise ReportNotFound()
    _ensure_open(report)
    steps = _steps(await repository.form_settings(db, report.form_id))
    if not steps:
        raise ApprovalNotSet()
    version = await forms.get_version_definition(
        db, workspace_id, report.form_version_id, published_only=False
    )
    if calc.missing_human(version.definition, report.answers):
        raise HumanFieldsMissing()
    if await findings.open_count_for_report(db, workspace_id, report.id):
        raise FindingsOpen()
    done = await repository.list_approvals(db, report.id)
    index = len(done)
    step = steps[index] if index < len(steps) else None
    if step is None:
        raise ReportAlreadyVerified()
    if user_id not in step.user_ids:
        raise NotYourStep()
    user = await repository.get_user(db, user_id)
    if user is None or user.password_hash is None:
        raise PasswordNotSet()
    if not await asyncio.to_thread(verify_password, request.password, user.password_hash):
        raise WrongPassword(field="password")
    now = now_utc()
    comment = request.comment.strip() if request.comment else None
    db.add(
        ReportApproval(
            workspace_id=workspace_id,
            report_id=report.id,
            step_index=index,
            step_name=step.name,
            user_id=user_id,
            comment=comment or None,
            signed_at=now,
        )
    )
    await audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=user_id,
        action="report.signed",
        target=str(report.id),
        details={"code": report.code, "step": index, "name": step.name},
    )
    if index == len(steps) - 1:
        report.verified_at = now
        report.verified_by_user_id = user_id
        report.review_status = "approved"
        _updated(db, report)
        await webhooks.record(
            db, workspace_id, "report.verified", _verified_payload(report, version.definition)
        )
        await audit.record(
            db,
            workspace_id=workspace_id,
            actor_user_id=user_id,
            action="report.verified",
            target=str(report.id),
            details={"code": report.code, "chain": len(steps)},
        )
    await db.commit()
    return await get_report_detail(db, workspace_id, report_id)


async def approve_report(
    db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID, user_id: uuid.UUID
) -> ReportDetailOut:
    return await verify_report(db, workspace_id, report_id, user_id, action="report.approved")


async def reject_report(
    db: AsyncSession, workspace_id: uuid.UUID, report_id: uuid.UUID, user_id: uuid.UUID, reason: str
) -> ReportDetailOut:
    """Not used in the dashboard any more; the reason stays in the report's history."""
    report = await repository.get_report_for_update(db, workspace_id, report_id)
    if report is None:
        raise ReportNotFound()
    _ensure_open(report)
    report.review_status = "rejected"
    report.rejected_at = now_utc()
    report.rejected_by_user_id = user_id
    report.rejection_reason = reason.strip()
    _updated(db, report)
    await audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=user_id,
        action="report.rejected",
        target=str(report.id),
        details={"code": report.code, "reason": report.rejection_reason},
    )
    await db.commit()
    return await get_report_detail(db, workspace_id, report_id)


async def approve_passing(
    db: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, request: ApprovePassingRequest
) -> ApprovePassingOut:
    """ "Setujui yang lolos": every report that passed the automatic checks, in one step."""
    codes = await repository.approve_passing(
        db,
        workspace_id,
        user_id,
        now_utc(),
        form_id=request.form_id,
        extension_worker_id=request.extension_worker_id,
        since=request.since,
        until=request.until,
    )
    if codes:
        events.emit(db, workspace_id, "report.updated", {"count": len(codes), "status": "approved"})
        await audit.record(
            db,
            workspace_id=workspace_id,
            actor_user_id=user_id,
            action="report.approved_passing",
            target=str(request.form_id) if request.form_id else None,
            details={"count": len(codes), "codes": codes[:100]},
        )
    await db.commit()
    return ApprovePassingOut(approved=len(codes))


async def review_summary(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    form_id: uuid.UUID | None = None,
    extension_worker_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> ReviewSummaryOut:
    counts = await repository.count_per_review_status(
        db,
        workspace_id,
        form_id=form_id,
        extension_worker_id=extension_worker_id,
        since=since,
        until=until,
    )
    return ReviewSummaryOut(
        total=sum(counts.values()),
        auto_approved=counts.get("auto_approved", 0),
        needs_review=counts.get("needs_review", 0),
        re_requested=counts.get("re_requested", 0),
        approved=counts.get("approved", 0),
        rejected=counts.get("rejected", 0),
    )


def _ensure_open(report: Report) -> None:
    """Approved and rejected are final: no more corrections or review decisions."""
    if report.review_status == "rejected":
        raise ReportAlreadyRejected()
    if report.verified_at is not None or report.review_status == "approved":
        raise ReportAlreadyVerified()


async def _review(db: AsyncSession, report: Report, definition: FormDefinition) -> ReportReviewOut:
    by = report.rejected_by_user_id
    names = await repository.user_names(db, {by}) if by else {}
    return ReportReviewOut(
        needs_review=report.needs_review,
        status=report.review_status,  # type: ignore[arg-type]  # checked by the table
        reasons=[_reason(definition, r) for r in report.review_reasons],
        rejected_at=report.rejected_at,
        rejected_by=names.get(by) if by else None,
        rejection_reason=report.rejection_reason,
    )


async def _verification(db: AsyncSession, report: Report) -> ReportVerificationOut:
    by = report.verified_by_user_id
    names = await repository.user_names(db, {by}) if by else {}
    return ReportVerificationOut(
        verified=report.verified_at is not None,
        verified_at=report.verified_at,
        verified_by=names.get(by) if by else None,
    )


async def _corrections(
    db: AsyncSession, report_id: uuid.UUID, definition: FormDefinition
) -> list[ReportCorrectionOut]:
    rows = await repository.list_corrections(db, report_id)
    names = await repository.user_names(db, {r.user_id for r in rows if r.user_id})
    out = []
    for r in rows:
        f = definition.field(r.field_key)
        out.append(
            ReportCorrectionOut(
                field_key=r.field_key,
                label=f.label if f else r.field_key,
                old_display=display(f, r.old_value) if f else str(r.old_value),
                new_display=display(f, r.new_value) if f else str(r.new_value),
                reason=r.reason,
                by=names.get(r.user_id) if r.user_id else None,
                at=r.created_at,
            )
        )
    return out


# --- Voice Lab summary (roadmap 12.4) -----------------------------------------------------------


async def voice_summary(
    db: AsyncSession, workspace_id: uuid.UUID, extension_worker_id: uuid.UUID | None = None
) -> VoiceSummaryOut:
    """The Voice page's numbers, or one analyst's when `extension_worker_id` is given."""
    tz = await repository.get_timezone(db, workspace_id)
    now = now_utc().astimezone(tz)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month = today.replace(day=1)
    last_month = (month - timedelta(days=1)).replace(day=1)
    counts = await repository.voice_counts(
        db,
        workspace_id,
        extension_worker_id,
        today=today,
        yesterday=today - timedelta(days=1),
        month=month,
        last_month=last_month,
    )
    confidence = await repository.voice_confidence(
        db, workspace_id, extension_worker_id, now - timedelta(days=7)
    )
    fixes = await repository.voice_corrections(
        db, workspace_id, extension_worker_id, now - timedelta(days=30)
    )
    most_corrected = None
    if fixes.top is not None:
        version_id, key = fixes.top
        version = await forms.get_version_definition(
            db, workspace_id, version_id, published_only=False
        )
        f = version.definition.field(key)
        most_corrected = f.label if f else key
    return VoiceSummaryOut(
        total=counts.total,
        pending=counts.pending,
        verified=counts.total - counts.pending,
        today=counts.today,
        yesterday=counts.yesterday,
        today_telegram=counts.today_telegram,
        today_whatsapp=counts.today - counts.today_telegram,
        this_month=counts.this_month,
        last_month=counts.last_month,
        confidence_7d=confidence,
        corrected_share_30d=fixes.corrected / fixes.reports if fixes.reports else None,
        most_corrected=most_corrected,
    )


# --- Voice Lab export (roadmap 12.6) ------------------------------------------------------------

# Written in the request (B-0xx); the export job of dashboard.md takes over past this.
MAX_VOICE_EXPORT_ROWS = 5000


@dataclass(frozen=True)
class ExportFile:
    filename: str
    media_type: str
    content: bytes
    row_count: int


async def export_voice(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    form_id: uuid.UUID,
    fmt: exports.ExportFormat,
    since: datetime | None = None,
    until: datetime | None = None,
) -> ExportFile:
    """Verified voice reports of one structure, oldest first, as a file; logged in the audit
    trail. Unverified reports are never in it: only what a supervisor confirmed leaves Fluctuz."""
    form = await forms.get_form(db, workspace_id, form_id)
    rows = await repository.list_reports(
        db,
        workspace_id,
        form_id=form_id,
        extension_worker_id=None,
        region_id=None,
        conditions=None,
        needs_review=None,
        verified=True,
        voice=True,
        since=since,
        until=until,
        after=None,
        limit=MAX_VOICE_EXPORT_ROWS,
    )
    if len(rows) > MAX_VOICE_EXPORT_ROWS:
        raise ExportTooLarge()
    rows.reverse()

    version_ids = {r.report.form_version_id for r in rows}
    if form.current_version_id is not None:
        version_ids.add(form.current_version_id)
    versions = [
        await forms.get_version_definition(db, workspace_id, v, published_only=False)
        for v in version_ids
    ]
    versions.sort(key=lambda v: v.version, reverse=True)
    fields = exports.columns([v.definition for v in versions])

    zone = await repository.get_timezone(db, workspace_id)
    names = await repository.user_names(
        db, {r.report.verified_by_user_id for r in rows if r.report.verified_by_user_id}
    )
    export_rows = [
        exports.ExportRow(
            code=r.report.code,
            analyst=r.worker_name,
            received_at=r.report.received_at.astimezone(zone),
            verified_by=names.get(r.report.verified_by_user_id)
            if r.report.verified_by_user_id
            else None,
            verified_at=r.report.verified_at.astimezone(zone) if r.report.verified_at else None,
            answers=r.report.answers,
        )
        for r in rows
    ]
    content = await asyncio.to_thread(exports.write, fmt, exports.table(fields, export_rows))
    await audit.record(
        db,
        workspace_id=workspace_id,
        actor_user_id=user_id,
        action="report.voice_exported",
        target=str(form_id),
        details={
            "format": fmt,
            "row_count": len(rows),
            "since": since.isoformat() if since else None,
            "until": until.isoformat() if until else None,
        },
    )
    await db.commit()
    return ExportFile(
        filename=exports.filename(form.name, now_utc().astimezone(zone), fmt),
        media_type=exports.MEDIA_TYPES[fmt],
        content=content,
        row_count=len(rows),
    )


async def expire_photos(
    db: AsyncSession, workspace_id: uuid.UUID, before: datetime, limit: int
) -> int:
    """Retention (roadmap 7.4): photos of reports received before `before` lose their file and
    row; the report itself stays. Returns how many went. The caller commits."""
    rows = await repository.list_photos_received_before(db, workspace_id, before, limit)
    if not rows:
        return 0
    storage = get_storage()
    for _, key in rows:
        if not key.startswith("telegram:"):  # a Telegram reference has no stored file
            await storage.delete(key)
            if images.is_image_key(key):
                await storage.delete(images.thumb_key(key))
    await repository.delete_photos(db, [photo_id for photo_id, _ in rows])
    return len(rows)


async def photo_keys_in_use(db: AsyncSession, keys: list[str]) -> set[str]:
    """Which of these stored files are report photos (retention keeps them, 7.4)."""
    return await repository.photo_keys_in_use(db, keys) if keys else set()


async def last_answers(
    db: AsyncSession, workspace_id: uuid.UUID, worker_id: uuid.UUID, form_id: uuid.UUID
) -> dict[str, Any]:
    """Answers of the worker's latest report on a structure, for the chat to offer again."""
    return await repository.last_answers(db, workspace_id, worker_id, form_id)


async def worker_progress(
    db: AsyncSession, workspace_id: uuid.UUID, worker_id: uuid.UUID, today: date, tz: ZoneInfo
) -> repository.WorkerProgress:
    """The worker's reports this week (from Monday) and today, in the workspace's time zone."""
    day_start = datetime.combine(today, time.min, tzinfo=tz)
    week_start = day_start - timedelta(days=today.weekday())
    return await repository.worker_progress(db, workspace_id, worker_id, week_start, day_start)
