"""The wizard's Uji step (roadmap 3.12): POST /forms/{id}/test-sessions replays the test chat on
the draft with the bot's own engine, stores nothing, and notes a finished test in the audit log
(the setup checklist reads it, roadmap 4.5)."""

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai import answers
from app.modules.audit.models import AuditLog
from app.modules.conversations.models import Conversation
from app.modules.reports.models import Report
from app.modules.workspaces.models import Workspace
from tests.conftest import add_member, sign_in

URL = "/api/v1/forms"
SURVEY: dict[str, Any] = {
    "fields": [
        {"key": "luas", "type": "number", "label": "Luas lahan",
         "question": "Berapa luas lahannya?", "unit": "ha", "max": 50},
        {"key": "kondisi", "type": "single_choice", "label": "Kondisi",
         "question": "Bagaimana kondisinya?",
         "options": [{"value": "sehat", "label": "Sehat"},
                     {"value": "terserang", "label": "Terserang"}]},
        {"key": "foto", "type": "photo", "label": "Foto lahan", "question": "Kirim foto lahan.",
         "required": False},
    ],
    "rules": [],
}  # fmt: skip
CHAT: list[dict[str, Any]] = [
    {"text": "mulai"},
    {"text": "2,5 hektar"},
    {"button": "opt:sehat"},
    {"photo": True},
    {"button": "done"},  # the photo field takes more photos until "Selesai"
]


@pytest.fixture
async def editor(client: AsyncClient, db: AsyncSession, organization: Workspace) -> AsyncClient:
    await add_member(db, organization.id, email="fajar@contoh.id", role="form_editor")
    return await sign_in(client, "fajar@contoh.id", organization.id)


async def _draft(editor: AsyncClient, definition: dict[str, Any]) -> str:
    response = await editor.post(URL, json={"name": "Survei Uji", "definition": definition})
    assert response.status_code == 200, response.json()
    return response.json()["data"]["id"]


async def _test(editor: AsyncClient, form_id: str, messages: list[dict[str, Any]]) -> Any:
    response = await editor.post(f"{URL}/{form_id}/test-sessions", json={"messages": messages})
    assert response.status_code == 200, response.json()
    return response.json()["data"]


async def _count(db: AsyncSession, model: Any, **where: Any) -> int:
    query = select(func.count()).select_from(model).filter_by(**where)
    return int(await db.scalar(query) or 0)


async def test_the_draft_runs_through_the_bots_engine(
    editor: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    form_id = await _draft(editor, SURVEY)
    data = await _test(editor, form_id, CHAT)
    assert [t["message"] for t in data["turns"]] == [None, 0, 1, 2, 3, 4]
    assert "1/3 Berapa luas lahannya?" in data["turns"][1]["replies"][0]["text"]
    choice = data["turns"][2]["replies"][0]
    assert [b["value"] for b in choice["buttons"]] == ["opt:sehat", "opt:terserang"]
    assert data["status"] == "confirming_summary"
    assert data["answers"] == [
        {"key": "luas", "label": "Luas lahan", "value": "2,5 ha"},
        {"key": "kondisi", "label": "Kondisi", "value": "Sehat"},
        {"key": "foto", "label": "Foto lahan", "value": "1 foto"},
    ]
    # A test only replays: no conversation, no report, no audit entry until it is sent.
    assert await _count(db, Conversation, workspace_id=organization.id) == 0
    assert await _count(db, AuditLog, workspace_id=organization.id, action="form.test_run") == 0


async def test_wrong_answers_get_the_bots_replies(editor: AsyncClient) -> None:
    form_id = await _draft(editor, SURVEY)
    data = await _test(editor, form_id, [{"text": "mulai"}, {"text": "80 ha"}])
    assert data["status"] == "asking" and data["answers"] == []
    assert "50" in data["turns"][-1]["replies"][0]["text"]  # out of range, asked again


async def test_a_sent_report_is_noted_once(
    editor: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    form_id = await _draft(editor, SURVEY)
    sent = [*CHAT, {"text": "ya"}]
    data = await _test(editor, form_id, sent)
    assert data["status"] == "submitted"
    assert "UJI-0001" in data["turns"][-1]["replies"][0]["text"]
    assert await _count(db, Report, workspace_id=organization.id) == 0
    # Replaying the same finished chat with one more message does not note it again.
    await _test(editor, form_id, [*sent, {"text": "terima kasih"}])
    notes = await _count(db, AuditLog, workspace_id=organization.id, action="form.test_run")
    assert notes == 1


async def test_an_incomplete_draft_cannot_be_tested(editor: AsyncClient) -> None:
    form_id = await _draft(editor, {"fields": [], "rules": []})
    response = await editor.post(f"{URL}/{form_id}/test-sessions", json={"messages": []})
    assert response.status_code == 422
    assert response.json()["errors"][0]["code"] == "draft_not_testable"


async def test_only_editors_of_this_workspace(
    editor: AsyncClient, db: AsyncSession, organization: Workspace
) -> None:
    form_id = await _draft(editor, SURVEY)
    await add_member(db, organization.id, email="peninjau@contoh.id", role="reviewer")
    await sign_in(editor, "peninjau@contoh.id", organization.id)
    body = {"messages": []}
    assert (await editor.post(f"{URL}/{form_id}/test-sessions", json=body)).status_code == 403

    other = Workspace(name="Dinas Lain", type="organization")
    db.add(other)
    await db.flush()
    await add_member(db, other.id, email="rani@contoh.id", role="admin")
    await sign_in(editor, "rani@contoh.id", other.id)
    assert (await editor.post(f"{URL}/{form_id}/test-sessions", json=body)).status_code == 404


async def test_the_agent_test_chat_still_replays_the_published_version(
    client: AsyncClient, organization: Workspace, user: Any
) -> None:
    """POST /agent/test shares the replay with the wizard test (regression after 3.12)."""
    await sign_in(client, user.email, organization.id)
    form_id = await _draft(client, SURVEY)
    assert (await client.post(f"{URL}/{form_id}/publish")).status_code == 200
    stored = (await client.get("/api/v1/agent/settings")).json()["data"]
    settings = {
        k: v
        for k, v in stored.items()
        if k not in ("updated_at", "ai_available", "voice_available")
    }
    response = await client.post(
        "/api/v1/agent/test",
        json={"form_id": form_id, "settings": settings, "messages": [{"text": "mulai"}]},
    )
    assert response.status_code == 200, response.json()
    data = response.json()["data"]
    assert data["status"] == "asking" and "answers" not in data
    assert "1/3 Berapa luas lahannya?" in data["turns"][-1]["replies"][0]["text"]


async def test_the_agent_test_chat_returns_and_replays_a_reading_of_several_answers(
    client: AsyncClient, organization: Workspace, user: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Jawab sekaligus (multi-answer-chat.md): the model's reading of a long message comes back
    as `ai_values`; sent back with the message, the replay uses it instead of asking again."""
    read: list[str] = []

    class Model:
        name = "fake"

        async def read_sentence(self, definition: Any, keys: Any, said: str, **_: Any) -> Any:
            read.append(said)
            return {"luas": "2.5", "kondisi": "sehat"}

    monkeypatch.setattr(answers, "sentence_override", Model())
    await sign_in(client, user.email, organization.id)
    form_id = await _draft(client, SURVEY)
    assert (await client.post(f"{URL}/{form_id}/publish")).status_code == 200
    stored = (await client.get("/api/v1/agent/settings")).json()["data"]
    settings = {
        k: v
        for k, v in stored.items()
        if k not in ("updated_at", "ai_available", "voice_available")
    }
    settings["multi_answers"] = True
    said = "lahannya kurang lebih dua hektaran lebih sedikit, kondisinya bagus"
    messages: list[dict[str, Any]] = [{"text": "mulai"}, {"text": said}]
    body = {"form_id": form_id, "settings": settings, "messages": messages}
    data = (await client.post("/api/v1/agent/test", json=body)).json()["data"]
    turn = data["turns"][-1]
    assert turn["ai_values"] == {"luas": "2.5", "kondisi": "sehat"}
    # The rules read the area by its unit and keep it; the condition is the model's.
    assert (
        turn["replies"][0]["text"]
        == "Saya catat:\n• Luas lahan: *2 ha*\n• Kondisi: *Sehat*\nBetul?"
    )
    assert any("sekaligus" in e for e in turn["events"])
    assert read == [said]

    messages[1]["ai_values"] = turn["ai_values"]
    again = (await client.post("/api/v1/agent/test", json=body)).json()["data"]
    assert again["turns"][-1]["replies"] == turn["replies"]
    assert read == [said]  # not asked again
