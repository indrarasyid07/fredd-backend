"""Forms (Struktur data) of the active workspace: list and read (any member), create, reopen,
autosave and discard the draft, import starter fields from a spreadsheet (form_editor), publish
and archive (admin)."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.deps import DB, AdminMember, EditorMember, ReviewerMember
from app.api.pagination import Cursor, Limit, decode_cursor, encode_cursor
from app.api.responses import ApiErrorResponse, ApiResponse, Pagination, ok
from app.modules.agent import service as agent
from app.modules.agent.schemas import FormTestIn, FormTestOut
from app.modules.forms import service
from app.modules.forms.schemas import (
    CreateFormRequest,
    FormCheckOut,
    FormDetailOut,
    FormImportOut,
    FormImportRequest,
    FormOut,
    FormProjectIn,
    UpdateFormRequest,
    VoiceTestOut,
    VoiceTestRequest,
)

router = APIRouter()

_ERR = {"model": ApiErrorResponse}
_GUARDS: dict[int | str, dict[str, Any]] = {400: _ERR, 401: _ERR, 403: _ERR, 404: _ERR}


@router.get("", response_model=ApiResponse[list[FormOut]], responses=_GUARDS)
async def list_forms(
    member: ReviewerMember,
    db: DB,
    limit: Limit = 20,
    cursor: Cursor = None,
    project_id: Annotated[
        uuid.UUID | None, Query(description="Hanya struktur di proyek ini (Langkah 2.8).")
    ] = None,
):
    items, more = await service.list_forms(
        db, member.workspace.id, before=decode_cursor(cursor, 1), limit=limit, project_id=project_id
    )
    next_cursor = encode_cursor([str(more)]) if more else None
    return ok(
        items,
        pagination=Pagination(next_cursor=next_cursor, limit=limit, has_more=more is not None),
    )


@router.post("", response_model=ApiResponse[FormDetailOut], responses={**_GUARDS, 422: _ERR})
async def create_form(body: CreateFormRequest, member: EditorMember, db: DB):
    form = await service.create_wizard_form(db, member.workspace.id, member.member.user_id, body)
    return ok(form, message="Draf struktur data dibuat.")


@router.post("/import", response_model=ApiResponse[FormImportOut], responses={**_GUARDS, 422: _ERR})
async def import_form_fields(body: FormImportRequest, _: EditorMember):
    """Read starter fields from an .xlsx or .csv (≤ 2 MB, first sheet): the Fluctuz template
    (Label, Tipe, Pertanyaan, Wajib, Satuan, Pilihan) or a sheet with one column per answer.
    Nothing is stored; the wizard puts the fields in its draft."""
    result = service.import_spreadsheet(body.filename, body.content_base64)
    return ok(result, message=f"{len(result.fields)} isian terbaca dari berkas.")


@router.get("/{form_id}", response_model=ApiResponse[FormDetailOut], responses=_GUARDS)
async def get_form(form_id: uuid.UUID, member: ReviewerMember, db: DB):
    return ok(await service.get_form_detail(db, member.workspace.id, form_id))


@router.patch(
    "/{form_id}",
    response_model=ApiResponse[FormDetailOut],
    responses={**_GUARDS, 409: _ERR, 422: _ERR},
)
async def update_form(form_id: uuid.UUID, body: UpdateFormRequest, member: EditorMember, db: DB):
    return ok(
        await service.update_form(db, member.workspace.id, form_id, body),
        message="Perubahan tersimpan.",
    )


@router.post(
    "/{form_id}/voice-test",
    response_model=ApiResponse[VoiceTestOut],
    responses={**_GUARDS, 409: _ERR, 422: _ERR},
)
async def voice_test(form_id: uuid.UUID, body: VoiceTestRequest, member: EditorMember, db: DB):
    """What Fluctuz reads from a spoken sentence with the draft (Voice Lab, roadmap 12.2).
    Nothing is stored."""
    return ok(await service.voice_test(db, member.workspace.id, form_id, body.text))


@router.post(
    "/{form_id}/validate",
    response_model=ApiResponse[FormCheckOut],
    responses={**_GUARDS, 409: _ERR},
)
async def validate_form(form_id: uuid.UUID, member: EditorMember, db: DB):
    """Automatic checks of the draft. Problems are data, not a failed request: always 200."""
    return ok(await service.check_form(db, member.workspace.id, form_id))


@router.post(
    "/{form_id}/test-sessions",
    response_model=ApiResponse[FormTestOut],
    responses={**_GUARDS, 409: _ERR},
)
async def test_form(form_id: uuid.UUID, data: FormTestIn, member: EditorMember, db: DB):
    """The wizard's Uji step (roadmap 3.12): replay the test chat on the draft with the bot's
    engine. Nothing is stored or sent; a finished test ticks "Uji coba chat" on the setup
    checklist."""
    result = await agent.run_form_test(
        db, member.workspace.id, member.member.user_id, form_id, data
    )
    return ok(result)


@router.post(
    "/{form_id}/publish",
    response_model=ApiResponse[FormDetailOut],
    responses={**_GUARDS, 409: _ERR, 422: _ERR},
)
async def publish_form(form_id: uuid.UUID, member: AdminMember, db: DB):
    form = await service.publish_form(db, member.workspace.id, member.member.user_id, form_id)
    return ok(form, message="Struktur data aktif. Penyuluh bisa mulai melapor.")


@router.post(
    "/{form_id}/draft", response_model=ApiResponse[FormDetailOut], responses={**_GUARDS, 409: _ERR}
)
async def open_draft(form_id: uuid.UUID, member: EditorMember, db: DB):
    """Reopen an active form for changes: a new draft version copied from the active one. The
    active version stays in use until the draft is published. Returns the open draft if any."""
    form = await service.open_draft(db, member.workspace.id, member.member.user_id, form_id)
    return ok(form, message="Struktur data dibuka untuk diubah. Versi aktif tetap dipakai.")


@router.delete(
    "/{form_id}/draft", response_model=ApiResponse[FormDetailOut], responses={**_GUARDS, 409: _ERR}
)
async def discard_draft(form_id: uuid.UUID, member: EditorMember, db: DB):
    """Throw away unpublished changes to an active form. A form never published keeps its draft."""
    form = await service.discard_draft(db, member.workspace.id, member.member.user_id, form_id)
    return ok(form, message="Perubahan dibuang. Versi aktif tetap dipakai.")


@router.post("/{form_id}/archive", response_model=ApiResponse[FormDetailOut], responses=_GUARDS)
async def archive_form(form_id: uuid.UUID, member: AdminMember, db: DB):
    form = await service.archive_form(db, member.workspace.id, member.member.user_id, form_id)
    return ok(form, message="Struktur data diarsipkan.")


@router.put("/{form_id}/project", response_model=ApiResponse[FormOut], responses=_GUARDS)
async def move_form_to_project(
    form_id: uuid.UUID, body: FormProjectIn, member: EditorMember, db: DB
):
    """Put the form in a project of this workspace, or take it out of any (`project_id: null`).
    Works in every status; the form's versions do not change."""
    form = await service.set_form_project(db, member.workspace.id, form_id, body)
    message = (
        "Struktur dipindahkan ke proyek."
        if body.project_id
        else "Struktur dikeluarkan dari proyek."
    )
    return ok(form, message=message)
