"""Pengaturan agent: the organization's agent settings, a preview, and a test chat."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import DB, AdminMember, ReviewerMember
from app.api.responses import ApiErrorResponse, ApiResponse, ok
from app.modules.agent import pause, rules, service, stats
from app.modules.agent.rules_schemas import EscalationRules, EscalationRulesOut
from app.modules.agent.schemas import (
    AgentPreviewOut,
    AgentSettings,
    AgentSettingsOut,
    AgentTestIn,
    AgentTestOut,
)
from app.modules.agent.stats_schemas import AgentStatsOut
from app.modules.ai import diagnostics, usage
from app.modules.ai.diagnostics import AiDiagnosticsOut, Check
from app.modules.ai.usage import AiUsageOut

router = APIRouter()

_ERR = {"model": ApiErrorResponse}


@router.get(
    "/settings",
    response_model=ApiResponse[AgentSettingsOut],
    responses={401: _ERR, 403: _ERR},
)
async def get_settings(member: ReviewerMember, db: DB):
    """How the agent speaks to this organization's extension workers."""
    return ok(await service.get_settings_out(db, member.workspace_id))


@router.put(
    "/settings",
    response_model=ApiResponse[AgentSettingsOut],
    responses={401: _ERR, 403: _ERR, 422: _ERR},
)
async def update_settings(data: AgentSettings, member: AdminMember, db: DB):
    """Save the settings; the bot uses them from the next message. Admin only."""
    return ok(await service.update_settings(db, member, data))


@router.post(
    "/preview",
    response_model=ApiResponse[AgentPreviewOut],
    responses={401: _ERR, 403: _ERR, 422: _ERR},
)
async def preview(
    data: AgentSettings,
    member: ReviewerMember,
    topic: Annotated[str | None, Query(max_length=160)] = None,
):
    """The greeting, report opening and closing lines these settings produce. Nothing is saved.
    `topic`: the report title to show (default: a sample structure)."""
    del member
    return ok(service.preview(data, topic))


@router.post(
    "/test",
    response_model=ApiResponse[AgentTestOut],
    responses={401: _ERR, 403: _ERR, 404: _ERR, 409: _ERR, 422: _ERR},
)
async def test_chat(data: AgentTestIn, member: AdminMember, db: DB):
    """Replay a test chat with these settings on one data structure. Nothing is stored or sent
    to extension workers; answers the rules cannot read may go to the language model."""
    return ok(await service.run_test(db, member.workspace_id, data))


@router.get(
    "/rules",
    response_model=ApiResponse[EscalationRulesOut],
    responses={401: _ERR, 403: _ERR},
)
async def get_rules(member: ReviewerMember, db: DB):
    """Aturan ambil alih (roadmap 6.7). Never saved → the four suggested rules, all off."""
    return ok(await rules.get_rules_out(db, member.workspace_id))


@router.put(
    "/rules",
    response_model=ApiResponse[EscalationRulesOut],
    responses={401: _ERR, 403: _ERR, 422: _ERR},
)
async def save_rules(data: EscalationRules, member: AdminMember, db: DB):
    """Replace the organization's rules; the bot uses them from the next message. Admin only."""
    return ok(await rules.save_rules(db, member, data), message="Aturan ambil alih disimpan.")


@router.get(
    "/status", response_model=ApiResponse[pause.AgentStatusOut], responses={401: _ERR, 403: _ERR}
)
async def get_status(member: ReviewerMember, db: DB):
    """Whether the organization's agent is paused (the dashboard's banner, roadmap 6.6)."""
    return ok(await pause.status(db, member.workspace_id))


@router.post(
    "/pause", response_model=ApiResponse[pause.AgentStatusOut], responses={401: _ERR, 403: _ERR}
)
async def pause_agent(member: AdminMember, db: DB):
    """Stop Fluctuz answering this organization's workers; messages are still stored. Admin."""
    return ok(await pause.set_paused(db, member, True), message="Agent dijeda.")


@router.post(
    "/resume", response_model=ApiResponse[pause.AgentStatusOut], responses={401: _ERR, 403: _ERR}
)
async def resume_agent(member: AdminMember, db: DB):
    """Fluctuz answers again from the worker's next message. Admin."""
    return ok(await pause.set_paused(db, member, False), message="Agent aktif kembali.")


@router.get("/stats", response_model=ApiResponse[AgentStatsOut], responses={401: _ERR, 403: _ERR})
async def get_stats(member: ReviewerMember, db: DB):
    """Aktivitas Agent's numbers for today in the workspace's time zone: summary cards, chats per
    hour, what the bot's messages did, and the channels' state."""
    return ok(await stats.stats(db, member.workspace_id))


@router.get(
    "/ai-diagnostics",
    response_model=ApiResponse[AiDiagnosticsOut],
    responses={401: _ERR, 403: _ERR, 422: _ERR},
)
async def ai_diagnostics(
    member: AdminMember,
    check: Annotated[list[Check] | None, Query()] = None,
):
    """Why voice notes or AI reading fail on this server, without shell access: the server's AI
    settings (API keys only as their kind, never the key), the last failed provider calls with
    the provider's own message, and, per `check` (`speech`, `llm`), one live call with these
    settings. Admin only; the settings and errors are the server's, not the organization's."""
    del member
    return ok(await diagnostics.diagnose(check or []))


@router.get(
    "/ai-usage",
    response_model=ApiResponse[AiUsageOut],
    responses={401: _ERR, 403: _ERR, 422: _ERR},
)
async def ai_usage(
    member: AdminMember,
    db: DB,
    days: Annotated[int, Query(ge=1, le=90)] = 30,
):
    """The organization's AI call log over the last `days`: calls, failures, cost (chat and
    background jobs, the test chat apart), cost per report, median speed per job, what workers
    did with the models' answers, and cost per model. Admin only."""
    return ok(await usage.usage(db, member.workspace_id, days))
