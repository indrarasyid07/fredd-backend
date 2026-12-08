"""Field reports of the active workspace (roadmap 4.3): list and detail, for reviewers up."""

import logging
import uuid
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import Response

from app.api.deps import DB, EditorMember, ReviewerMember
from app.api.pagination import Cursor, Limit, decode_cursor, encode_cursor
from app.api.responses import ApiErrorResponse, ApiResponse, Pagination, ok
from app.modules.reports import assignments, export_schedules, jobs, report_exports, service
from app.modules.reports.exports import MEDIA_TYPES, ExportFormat
from app.modules.reports.schemas import (
    ApprovePassingOut,
    ApprovePassingRequest,
    AssigneeOut,
    AssignmentOut,
    AssignRequest,
    ConditionFilter,
    CorrectValueRequest,
    CreateExportRequest,
    CreateExportScheduleRequest,
    ExportColumnOptionOut,
    ExportScheduleOut,
    ExportSpan,
    RejectReportRequest,
    ReportCountOut,
    ReportDetailOut,
    ReportExportOut,
    ReportListItemOut,
    ReviewStatus,
    ReviewSummaryOut,
    SignReportRequest,
    UpdateExportScheduleRequest,
    VoiceSummaryOut,
)

logger = logging.getLogger(__name__)
router = APIRouter()

_ERR = {"model": ApiErrorResponse}
_GUARDS: dict[int | str, dict[str, Any]] = {400: _ERR, 401: _ERR, 403: _ERR, 404: _ERR}


@router.get("", response_model=ApiResponse[list[ReportListItemOut]], responses=_GUARDS)
async def list_reports(
    member: ReviewerMember,
    db: DB,
    form_id: uuid.UUID | None = None,
    extension_worker_id: uuid.UUID | None = None,
    region_id: uuid.UUID | None = None,
    condition: Annotated[
        list[ConditionFilter] | None,
        Query(description="Saring kondisi (boleh lebih dari satu); `unknown` = tanpa kondisi."),
    ] = None,
    needs_review: bool | None = None,
    review_status: Annotated[
        list[ReviewStatus] | None,
        Query(description="Saring status tinjauan (boleh lebih dari satu)."),
    ] = None,
    verified: bool | None = None,
    voice: Annotated[
        bool | None, Query(description="true: hanya laporan dari pesan suara (Voice Lab).")
    ] = None,
    subject_id: Annotated[
        uuid.UUID | None, Query(description="Hanya laporan tentang satu subjek (riwayat subjek).")
    ] = None,
    since: Annotated[datetime | None, Query(description="Diterima sejak (inklusif).")] = None,
    until: Annotated[datetime | None, Query(description="Diterima sebelum (eksklusif).")] = None,
    q: Annotated[
        str | None,
        Query(max_length=100, description="Cari kode laporan, nama penyuluh, atau nama wilayah."),
    ] = None,
    limit: Limit = 20,
    cursor: Cursor = None,
):
    items, more = await service.list_reports(
        db,
        member.workspace_id,
        form_id=form_id,
        extension_worker_id=extension_worker_id,
        region_id=region_id,
        conditions=list(condition) if condition else None,
        needs_review=needs_review,
        verified=verified,
        voice=voice,
        since=since,
        until=until,
        after=decode_cursor(cursor, 2),
        limit=limit,
        q=q,
        review_statuses=list(review_status) if review_status else None,
        subject_id=subject_id,
    )
    next_cursor = encode_cursor(more) if more else None
    return ok(
        items,
        pagination=Pagination(next_cursor=next_cursor, limit=limit, has_more=more is not None),
    )


@router.get("/voice-summary", response_model=ApiResponse[VoiceSummaryOut], responses=_GUARDS)
async def voice_summary(
    member: ReviewerMember,
    db: DB,
    extension_worker_id: Annotated[
        uuid.UUID | None, Query(description="Hanya Voice dari satu analis (profil analis).")
    ] = None,
):
    """Counts for the Voice page (roadmap 12.4): today by channel, waiting for verification,
    this and last month, mean speech confidence over 7 days and the most corrected field over
    30 days. Days follow the workspace time zone."""
    return ok(await service.voice_summary(db, member.workspace_id, extension_worker_id))


_FILE = {"schema": {"type": "string", "format": "binary"}}


@router.get(
    "/voice-export",
    response_class=Response,
    responses={
        200: {
            "description": "Berkas CSV atau Excel.",
            "content": {MEDIA_TYPES["csv"]: _FILE, MEDIA_TYPES["xlsx"]: _FILE},
        },
        **_GUARDS,
        422: _ERR,
    },
)
async def export_voice_reports(
    member: EditorMember,
    db: DB,
    form_id: uuid.UUID,
    format: Annotated[ExportFormat, Query(description="`csv` atau `xlsx`.")] = "csv",  # noqa: A002
    since: Annotated[datetime | None, Query(description="Diterima sejak (inklusif).")] = None,
    until: Annotated[datetime | None, Query(description="Diterima sebelum (eksklusif).")] = None,
) -> Response:
    """Verified Voice Lab results of one structure as a file (roadmap 12.6), at most 5.000
    rows; errors before the file use the standard JSON format."""
    file = await service.export_voice(
        db,
        member.workspace_id,
        member.member.user_id,
        form_id=form_id,
        fmt=format,
        since=since,
        until=until,
    )
    return Response(
        content=file.content,
        media_type=file.media_type,
        headers={"Content-Disposition": f'attachment; filename="{file.filename}"'},
    )


@router.get("/count", response_model=ApiResponse[ReportCountOut], responses={**_GUARDS, 422: _ERR})
async def count_reports(
    member: ReviewerMember,
    db: DB,
    range: Annotated[  # noqa: A002
        ExportSpan, Query(description="`today`, `7d`, `30d` (termasuk hari ini), atau `custom`.")
    ] = "7d",
    start: Annotated[
        date | None, Query(alias="from", description="Tanggal lokal awal untuk `custom`.")
    ] = None,
    to: Annotated[date | None, Query(description="Tanggal lokal akhir untuk `custom`.")] = None,
    form_id: uuid.UUID | None = None,
    region_id: Annotated[list[uuid.UUID] | None, Query(description="Boleh berulang.")] = None,
    condition: Annotated[
        list[ConditionFilter] | None,
        Query(description="Boleh berulang; `unknown` = tanpa kondisi."),
    ] = None,
):
    """How many reports a download would hold (the download dialog, roadmap 5.4); days follow
    the workspace time zone."""
    n = await report_exports.count(
        db,
        member.workspace_id,
        span=range,
        start=start,
        end=to,
        form_id=form_id,
        region_ids=region_id or [],
        conditions=condition or [],
    )
    return ok(ReportCountOut(count=n))


@router.post(
    "/exports",
    response_model=ApiResponse[ReportExportOut],
    responses={**_GUARDS, 422: _ERR, 429: _ERR},
)
async def create_export(body: CreateExportRequest, member: EditorMember, db: DB):
    """Start a download (Excel or CSV; PDF later). The file is written in the background: poll
    `GET /reports/exports/{id}` until `done` or `failed`. At most 3 running per workspace."""
    out = await report_exports.create_export(db, member, body)
    try:
        await jobs.write_export_job.kiq(str(out.id))
    except Exception:  # the request is saved; a queue outage leaves it `queued`, not lost
        logger.warning("export %s not queued", out.id, exc_info=True)
    if out.status == "queued":
        out = await report_exports.get_export(db, member, out.id)  # inline jobs already ran
    return ok(out, message="Berkas sedang dibuat.")


@router.get(
    "/export-schedules",
    response_model=ApiResponse[list[ExportScheduleOut]],
    responses=_GUARDS,
)
async def list_export_schedules(member: EditorMember, db: DB):
    """Scheduled downloads of the workspace (at most 10)."""
    return ok(await export_schedules.list_schedules(db, member))


@router.post(
    "/export-schedules",
    response_model=ApiResponse[ExportScheduleOut],
    responses={**_GUARDS, 404: _ERR, 422: _ERR},
)
async def create_export_schedule(body: CreateExportScheduleRequest, member: EditorMember, db: DB):
    """A download made every day (yesterday) or week (7 days up to yesterday) at a local hour;
    recipients (members) get an email with a link to download it."""
    out = await export_schedules.create_schedule(db, member, body)
    return ok(out, message="Jadwal unduhan dibuat.")


@router.patch(
    "/export-schedules/{schedule_id}",
    response_model=ApiResponse[ExportScheduleOut],
    responses={**_GUARDS, 404: _ERR},
)
async def update_export_schedule(
    schedule_id: uuid.UUID, body: UpdateExportScheduleRequest, member: EditorMember, db: DB
):
    """Pause or resume a schedule."""
    return ok(await export_schedules.update_schedule(db, member, schedule_id, body))


@router.delete(
    "/export-schedules/{schedule_id}",
    response_model=ApiResponse[None],
    responses={**_GUARDS, 404: _ERR},
)
async def delete_export_schedule(schedule_id: uuid.UUID, member: EditorMember, db: DB):
    await export_schedules.delete_schedule(db, member, schedule_id)
    return ok(None, message="Jadwal unduhan dihapus.")


@router.get(
    "/exports/columns",
    response_model=ApiResponse[list[ExportColumnOptionOut]],
    responses={**_GUARDS, 404: _ERR},
)
async def export_columns(form_id: uuid.UUID, member: EditorMember, db: DB):
    """The columns a download of this structure can use in `columns`, with default headers."""
    return ok(await report_exports.column_options(db, member.workspace_id, form_id))


@router.get("/exports/{export_id}", response_model=ApiResponse[ReportExportOut], responses=_GUARDS)
async def get_export(export_id: uuid.UUID, member: ReviewerMember, db: DB):
    """Status of a download; the person who asked, its schedule's recipients, or an admin."""
    return ok(await report_exports.get_export(db, member, export_id))


@router.get(
    "/exports/{export_id}/download",
    response_class=Response,
    responses={
        200: {
            "description": "Berkas CSV atau Excel.",
            "content": {MEDIA_TYPES["csv"]: _FILE, MEDIA_TYPES["xlsx"]: _FILE},
        },
        **_GUARDS,
        409: _ERR,
        410: _ERR,
    },
)
async def download_export(export_id: uuid.UUID, member: ReviewerMember, db: DB) -> Response:
    """The finished file (7 days after it was written); every download goes in the audit
    trail. Errors before the file use the standard JSON format."""
    file = await report_exports.download(db, member, export_id)
    return Response(
        content=file.content,
        media_type=file.media_type,
        headers={"Content-Disposition": f'attachment; filename="{file.filename}"'},
    )


@router.get("/review-summary", response_model=ApiResponse[ReviewSummaryOut], responses=_GUARDS)
async def review_summary(
    member: ReviewerMember,
    db: DB,
    form_id: uuid.UUID | None = None,
    extension_worker_id: uuid.UUID | None = None,
    since: Annotated[datetime | None, Query(description="Diterima sejak (inklusif).")] = None,
    until: Annotated[datetime | None, Query(description="Diterima sebelum (eksklusif).")] = None,
):
    """Counts per review status for the queue's tabs (roadmap 5.3)."""
    summary = await service.review_summary(
        db,
        member.workspace_id,
        form_id=form_id,
        extension_worker_id=extension_worker_id,
        since=since,
        until=until,
    )
    return ok(summary)


@router.post(
    "/approve-passing",
    response_model=ApiResponse[ApprovePassingOut],
    responses={**_GUARDS, 422: _ERR},
)
async def approve_passing(body: ApprovePassingRequest, member: ReviewerMember, db: DB):
    """ "Setujui yang lolos": approve every report that passed the automatic checks."""
    result = await service.approve_passing(db, member.workspace_id, member.member.user_id, body)
    return ok(result, message=f"{result.approved} laporan disetujui.")


@router.get("/assignees", response_model=ApiResponse[list[AssigneeOut]], responses=_GUARDS)
async def list_assignees(member: ReviewerMember, db: DB):
    """Members who can be a report's follow-up officer (roadmap 5.6, D15), by name."""
    return ok(await assignments.assignees(db, member.workspace_id))


@router.get("/{report_id}", response_model=ApiResponse[ReportDetailOut], responses=_GUARDS)
async def get_report(report_id: uuid.UUID, member: ReviewerMember, db: DB):
    return ok(await service.get_report_detail(db, member.workspace_id, report_id))


@router.post(
    "/{report_id}/corrections",
    response_model=ApiResponse[ReportDetailOut],
    responses={**_GUARDS, 409: _ERR, 422: _ERR},
)
async def correct_report_value(
    report_id: uuid.UUID, body: CorrectValueRequest, member: ReviewerMember, db: DB
):
    """Replace one value with a reason (roadmap 12.5). Refused once the report is verified."""
    detail = await service.correct_value(
        db, member.workspace_id, report_id, member.member.user_id, body
    )
    return ok(detail, message="Nilai dikoreksi dan dicatat di jejak audit.")


@router.post(
    "/{report_id}/sign",
    response_model=ApiResponse[ReportDetailOut],
    responses={**_GUARDS, 409: _ERR},
)
async def sign_report(
    report_id: uuid.UUID, data: SignReportRequest, member: ReviewerMember, db: DB
):
    """Sign the next step of the structure's approval chain with your password (fitur umum
    Fase 5). The last signature verifies the report. Not a signer of that step → 403."""
    detail = await service.sign_report(
        db, member.workspace_id, report_id, member.member.user_id, data
    )
    return ok(detail, message="Tanda tangan tersimpan.")


@router.post(
    "/{report_id}/verify",
    response_model=ApiResponse[ReportDetailOut],
    responses={**_GUARDS, 409: _ERR},
)
async def verify_report(report_id: uuid.UUID, member: ReviewerMember, db: DB):
    """A supervisor confirms the values; corrections are no longer possible (roadmap 12.5)."""
    detail = await service.verify_report(db, member.workspace_id, report_id, member.member.user_id)
    return ok(detail, message="Laporan diverifikasi.")


@router.post(
    "/{report_id}/approve",
    response_model=ApiResponse[ReportDetailOut],
    responses={**_GUARDS, 409: _ERR},
)
async def approve_report(report_id: uuid.UUID, member: ReviewerMember, db: DB):
    """Review queue "Setujui laporan" (roadmap 5.3); the values are locked like a verification."""
    detail = await service.approve_report(db, member.workspace_id, report_id, member.member.user_id)
    return ok(detail, message="Laporan disetujui.")


@router.post(
    "/{report_id}/reject",
    response_model=ApiResponse[ReportDetailOut],
    responses={**_GUARDS, 409: _ERR, 422: _ERR},
)
async def reject_report(
    report_id: uuid.UUID, body: RejectReportRequest, member: ReviewerMember, db: DB
):
    """The report no longer counts in the dashboard; the reason stays in its history."""
    detail = await service.reject_report(
        db, member.workspace_id, report_id, member.member.user_id, body.reason
    )
    return ok(detail, message="Laporan ditolak.")


@router.get(
    "/{report_id}/assignment", response_model=ApiResponse[AssignmentOut | None], responses=_GUARDS
)
async def get_assignment(report_id: uuid.UUID, member: ReviewerMember, db: DB):
    """The report's follow-up officer (roadmap 5.6); null before anyone is assigned."""
    return ok(await assignments.get_assignment(db, member.workspace_id, report_id))


@router.put(
    "/{report_id}/assignment",
    response_model=ApiResponse[AssignmentOut],
    responses={**_GUARDS, 422: _ERR},
)
async def assign_report(report_id: uuid.UUID, body: AssignRequest, member: ReviewerMember, db: DB):
    """Assign or reassign a member as follow-up officer with a note; they get an email. Assigning
    a handled report opens the follow-up again."""
    result = await assignments.assign(
        db, member.workspace_id, member.member.user_id, report_id, body
    )
    return ok(
        result,
        message=f"Laporan ditugaskan ke {result.assignee.name if result.assignee else 'petugas'}.",
    )


@router.post(
    "/{report_id}/assignment/remind",
    response_model=ApiResponse[AssignmentOut],
    responses={**_GUARDS, 409: _ERR, 422: _ERR},
)
async def remind_assignee(report_id: uuid.UUID, member: ReviewerMember, db: DB):
    """Email the officer again; at most once an hour (409 `reminder_too_soon`)."""
    result = await assignments.remind(db, member.workspace_id, member.member.user_id, report_id)
    return ok(result, message="Pengingat dikirim ke petugas.")


@router.post(
    "/{report_id}/assignment/resolve",
    response_model=ApiResponse[AssignmentOut],
    responses={**_GUARDS, 409: _ERR},
)
async def resolve_assignment(report_id: uuid.UUID, member: ReviewerMember, db: DB):
    """ "Tandai ditangani"."""
    result = await assignments.resolve(db, member.workspace_id, member.member.user_id, report_id)
    return ok(result, message="Laporan ditandai ditangani.")
