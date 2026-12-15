"""Every API endpoint is either tenant-scoped (through `get_current_member`, B-051) or listed here
as deliberately public or user-level. A new endpoint without the guard fails this test until it
gets one or is added below with a reason (roadmap 10.1)."""

from collections.abc import Callable, Iterator
from typing import Any

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from app.api import deps
from app.core.config import settings
from app.main import app

# module:function of endpoints that need no workspace.
PUBLIC = {
    "app.api.v1.auth.router:login",
    "app.api.v1.auth.router:logout",
    "app.api.v1.auth.router:register",
    "app.api.v1.auth.router:verify_email",
    "app.api.v1.auth.router:resend_verification",
    "app.api.v1.auth.router:forgot_password",
    "app.api.v1.auth.router:reset_password",
    "app.api.v1.auth.router:google_login",
    "app.api.v1.auth.router:google_callback",
    "app.api.v1.invites.router:preview_invite",  # the invite token is the credential
    "app.api.v1.system.router:health",
    "app.api.webhooks.telegram:telegram_webhook",  # checked with the secret token header
    # The in-chat camera page: Telegram's signed launch data names the chat (telegram_webapp).
    "app.api.v1.telegram_camera.router:upload_photo",
    # Development only (never mounted elsewhere, app/api/router.py).
    "app.devtools.router:page",
    "app.devtools.router:history",
    "app.devtools.router:send",
}
# Tenant-scoped with their own membership check (workspaces.get_active_member + check_role, the
# same rules as get_current_member): GET /events also takes the workspace id from the query,
# because a browser EventSource cannot send the X-Workspace-Id header (roadmap 6.1).
OWN_MEMBER_CHECK = {
    "app.api.v1.events.router:events",
}
# Signed in, but not tied to one workspace.
USER_LEVEL = {
    "app.api.v1.auth.router:get_me",
    # The user's own sign-in sessions (roadmap 9.3): every query filters by the session's user.
    "app.api.v1.auth.router:list_sessions",
    "app.api.v1.auth.router:revoke_other_sessions",
    "app.api.v1.auth.router:revoke_session",
    "app.api.v1.invites.router:accept_invite",
}


def _routes(routes: list[Any]) -> Iterator[APIRoute]:
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):  # routers included lazily by newer FastAPI
            yield from _routes(route.original_router.routes)


def _calls(dependant: Dependant) -> Iterator[Callable[..., Any]]:
    for dep in dependant.dependencies:
        if dep.call is not None:
            yield dep.call
        yield from _calls(dep)


def _name(route: APIRoute) -> str:
    return f"{route.endpoint.__module__}:{route.endpoint.__name__}"


def test_every_endpoint_is_tenant_scoped_or_listed() -> None:
    unguarded = []
    seen = set()
    for route in _routes(app.routes):
        name = _name(route)
        seen.add(name)
        calls = set(_calls(route.dependant))
        if deps.get_current_member in calls or name in PUBLIC:
            continue
        if name in OWN_MEMBER_CHECK and deps.get_current_user in calls:
            continue
        if name in USER_LEVEL and deps.get_current_user in calls:
            continue
        unguarded.append(name)

    assert unguarded == []
    # Keep the lists honest: an entry whose endpoint is gone or renamed must be removed.
    missing = (PUBLIC | USER_LEVEL | OWN_MEMBER_CHECK) - seen
    if not settings.is_development:
        missing = {n for n in missing if not n.startswith("app.devtools.")}
    assert missing == set()
