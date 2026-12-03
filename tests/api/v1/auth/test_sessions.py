"""Sesi aktif (Pengaturan > Keamanan, roadmap 9.3): a user sees and signs out only their own
browsers, never the one they are using through this endpoint, and never someone else's."""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.modules.auth.models import User
from app.modules.workspaces.models import Workspace
from tests.conftest import ORIGIN, PASSWORD, add_member

SESSIONS = "/api/v1/auth/sessions"
ME = "/api/v1/auth/me"


@pytest.fixture
async def browsers(client: AsyncClient) -> AsyncIterator[list[AsyncClient]]:
    """Two more clients on the same app (another phone, another laptop)."""
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        AsyncClient(transport=transport, base_url="http://test", headers={"Origin": ORIGIN}) as a,
        AsyncClient(transport=transport, base_url="http://test", headers={"Origin": ORIGIN}) as b,
    ):
        yield [a, b]


async def _login(c: AsyncClient, email: str, agent: str) -> None:
    response = await c.post(
        "/api/v1/auth/login",
        json={"email": email, "password": PASSWORD},
        headers={"User-Agent": agent},
    )
    assert response.status_code == 200


async def test_lists_own_sessions_with_the_current_one_marked(
    client: AsyncClient, browsers: list[AsyncClient], user: User, db: AsyncSession
) -> None:
    await _login(client, user.email, "Laptop Chrome")
    await _login(browsers[0], user.email, "Phone Safari")
    stranger = await add_member_user(db)
    await _login(browsers[1], stranger.email, "Stranger")

    sessions = (await client.get(SESSIONS)).json()["data"]
    assert sorted(s["user_agent"] for s in sessions) == ["Laptop Chrome", "Phone Safari"]
    assert [s["user_agent"] for s in sessions if s["current"]] == ["Laptop Chrome"]


async def add_member_user(db: AsyncSession) -> User:
    """A user of another organization."""
    ws = Workspace(name="Lain", type="organization")
    db.add(ws)
    await db.flush()
    return await add_member(db, ws.id, email="orang@lain.id", role="admin")


async def test_revoking_another_session_signs_that_browser_out(
    client: AsyncClient, browsers: list[AsyncClient], user: User
) -> None:
    await _login(client, user.email, "Laptop")
    await _login(browsers[0], user.email, "Phone")
    phone = next(s for s in (await client.get(SESSIONS)).json()["data"] if not s["current"])

    response = await client.delete(f"{SESSIONS}/{phone['id']}")
    assert response.status_code == 200
    assert (await browsers[0].get(ME)).status_code == 401
    assert (await client.get(ME)).status_code == 200
    assert (await client.delete(f"{SESSIONS}/{phone['id']}")).status_code == 404  # already gone


async def test_current_session_is_not_revoked_here(client: AsyncClient, user: User) -> None:
    await _login(client, user.email, "Laptop")
    (current,) = (await client.get(SESSIONS)).json()["data"]
    response = await client.delete(f"{SESSIONS}/{current['id']}")
    assert response.status_code == 409
    assert response.json()["errors"][0]["code"] == "current_session"


async def test_someone_elses_session_is_not_found(
    client: AsyncClient, browsers: list[AsyncClient], user: User, db: AsyncSession
) -> None:
    stranger = await add_member_user(db)
    await _login(browsers[0], stranger.email, "Stranger")
    (theirs,) = (await browsers[0].get(SESSIONS)).json()["data"]
    await _login(client, user.email, "Laptop")

    response = await client.delete(f"{SESSIONS}/{theirs['id']}")
    assert response.status_code == 404
    assert (await browsers[0].get(ME)).status_code == 200


async def test_revoke_others_keeps_this_browser(
    client: AsyncClient, browsers: list[AsyncClient], user: User
) -> None:
    await _login(client, user.email, "Laptop")
    for i, b in enumerate(browsers):
        await _login(b, user.email, f"Phone {i}")

    response = await client.post(f"{SESSIONS}/revoke-others")
    assert response.json()["data"] == {"revoked": 2}
    assert [(await b.get(ME)).status_code for b in browsers] == [401, 401]
    assert (await client.get(ME)).status_code == 200


async def test_sessions_need_a_signed_in_user(client: AsyncClient) -> None:
    assert (await client.get(SESSIONS)).status_code == 401
    assert (await client.post(f"{SESSIONS}/revoke-others")).status_code == 401
