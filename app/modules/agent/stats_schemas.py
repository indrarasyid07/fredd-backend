"""GET /agent/stats: Aktivitas Agent's numbers for today in the workspace's time zone. Computed
here; the screen only formats (B-044)."""

import datetime as dt
from typing import Literal

from pydantic import BaseModel

AgentTask = Literal["collect", "remind", "clarify", "escalate", "other"]


class CountDeltaOut(BaseModel):
    value: int
    previous: int
    """Yesterday, from midnight to the same time."""
    delta_pct: float | None
    """Null when yesterday had none."""


class AgentShareOut(BaseModel):
    percent: int | None
    """Null when there is nothing to measure."""
    previous_percent: int | None


class AgentNeedsHelpOut(BaseModel):
    value: int
    """Conversations waiting for an admin now."""
    urgent: int
    """Of those: three failed answers, or an urgent rule."""


class AgentResponseOut(BaseModel):
    median_seconds: float | None
    previous_median_seconds: float | None


class AgentKpisOut(BaseModel):
    conversations: CountDeltaOut
    """Conversations a worker wrote in today."""
    active_workers: int
    reports: int
    """Reports made in a chat today (not rejected)."""
    automation: AgentShareOut
    """Of today's conversations, the share no admin took over today."""
    needs_help: AgentNeedsHelpOut
    response: AgentResponseOut
    """Median seconds from a worker's message to the bot's reply (replies within 5 minutes)."""


class AgentHourOut(BaseModel):
    hour: int
    """Local hour, 0–23."""
    conversations: int
    taken_over: int
    """Conversations an admin wrote in that hour."""


class AgentTaskOut(BaseModel):
    key: AgentTask
    count: int
    percent: int


class AgentTasksOut(BaseModel):
    total: int
    """Bot messages sent today (admins' messages left out)."""
    items: list[AgentTaskOut]


class AgentChannelOut(BaseModel):
    type: Literal["whatsapp", "telegram"]
    status: Literal["connected", "problem", "disabled", "not_connected"]


class AgentChannelsOut(BaseModel):
    items: list[AgentChannelOut]
    pending: int
    """This workspace's messages waiting to be sent now."""
    failed_today: int
    """This workspace's sends that gave up today."""
    checked_at: dt.datetime | None
    """When the bot's health was last checked (every 5 minutes); null if unknown."""


class AgentStatsOut(BaseModel):
    as_of: dt.datetime
    timezone: str
    date: dt.date
    kpis: AgentKpisOut
    hourly: list[AgentHourOut]
    """Every hour of today up to now."""
    tasks: AgentTasksOut
    channels: AgentChannelsOut
