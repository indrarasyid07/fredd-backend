"""GET /events: Server-Sent Events of the active workspace (reviewer and up, roadmap 6.1)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from app.api.deps import DB, CurrentUser
from app.api.responses import ApiErrorResponse
from app.modules.events import service
from app.modules.workspaces import service as workspaces
from app.modules.workspaces.service import ActiveMember

router = APIRouter()

_ERR = {"model": ApiErrorResponse}
_GUARDS: dict[int | str, dict[str, Any]] = {401: _ERR, 403: _ERR}


async def _member(
    user: CurrentUser,
    db: DB,
    workspace_id: Annotated[
        str | None,
        Query(
            description="Workspace aktif, seperti header `X-Workspace-Id`: EventSource di "
            "browser tidak bisa mengirim header."
        ),
    ] = None,
    x_workspace_id: Annotated[str | None, Header()] = None,
) -> ActiveMember:
    """The same check as every tenant endpoint (B-051): one of the user's own memberships,
    reviewer or above. Only the place the workspace id comes from differs."""
    member = await workspaces.get_active_member(
        db, user_id=user.id, workspace_id=x_workspace_id or workspace_id
    )
    return workspaces.check_role(member, "reviewer")


@router.get(
    "",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {"text/event-stream": {}},
            "description": "`report.created`, `report.updated`, `worker.activity`, "
            "`worker.joined`, `conversation.needs_help`, `export.ready`.",
        },
        **_GUARDS,
    },
)
async def events(
    request: Request,
    member: Annotated[ActiveMember, Depends(_member)],
    db: DB,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    # The stream lasts minutes: give the database connection back now, not when it ends.
    await db.close()
    return StreamingResponse(
        service.stream(member.workspace_id, last_event_id, request.is_disconnected),
        media_type="text/event-stream",
        # No caching, no compression (`no-transform`: a gzip layer, like the Next.js dev proxy,
        # would hold the events back until a buffer fills) and no proxy buffering (nginx).
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
