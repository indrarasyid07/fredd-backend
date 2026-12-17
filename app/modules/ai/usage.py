"""GET /agent/ai-usage: what the workspace's model calls cost, how fast they were, and what the
workers did with their answers, over the last `days` (the AI call log, ai/calls.py).

- cost: chat and background-job calls ("job"); the admin's test chat is apart (`test_cost_usd`)
  so it does not weigh on the cost per report;
- cost per report: that cost over the non-rejected reports made in a chat in the window;
- latency: the median of the calls that got an answer (not the failed ones);
- outcomes: per field a model gave, what the worker did — kept, changed, rejected, dropped;
  `accepted_pct` = kept over kept + changed + rejected (dropped drafts say nothing);
- unpriced: calls that got an answer but whose model has no price (`AI_PRICES` adds one).
"""

import datetime as dt
import uuid
from decimal import Decimal
from typing import Any, cast

from pydantic import BaseModel
from sqlalchemy import Float, case, func, literal_column, select
from sqlalchemy import cast as sql_cast
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import now_utc
from app.modules.ai.calls import Job, Outcome
from app.modules.ai.models import AiCall
from app.modules.reports.models import Report

OUTCOMES: tuple[Outcome, ...] = ("kept", "changed", "rejected", "dropped")


class OutcomesOut(BaseModel):
    kept: int = 0
    changed: int = 0
    rejected: int = 0
    dropped: int = 0
    accepted_pct: int | None = None
    """Kept over kept + changed + rejected; null when none of those."""


class AiUsageTotalsOut(BaseModel):
    calls: int
    failed: int
    cost_usd: float
    """Chat and background jobs; not the test chat."""
    test_cost_usd: float
    input_tokens: int
    output_tokens: int
    audio_seconds: float
    reports: int
    """Non-rejected reports made in a chat in the window."""
    cost_per_report_usd: float | None
    """Null when no report was made."""
    unpriced_calls: int
    """Calls with an answer whose model has no price: their cost is not counted."""


class AiUsageJobOut(BaseModel):
    job: Job
    calls: int
    failed: int
    median_latency_ms: int | None
    cost_usd: float
    outcomes: OutcomesOut


class AiUsageModelOut(BaseModel):
    model: str
    endpoint: str
    """The provider's host, e.g. api.openai.com."""
    calls: int
    cost_usd: float
    unpriced_calls: int


class AiUsageOut(BaseModel):
    days: int
    since: dt.datetime
    totals: AiUsageTotalsOut
    outcomes: OutcomesOut
    jobs: list[AiUsageJobOut]
    """Busiest first, then by name."""
    models: list[AiUsageModelOut]
    """Costliest first."""


def _dec(value: Any) -> Decimal:
    return Decimal(value or 0)


def _usd(value: Decimal) -> float:
    """Dollars to the micro-dollar the log keeps."""
    return float(value.quantize(Decimal("0.000001")))


def _outcomes(counts: dict[str, int]) -> OutcomesOut:
    out = OutcomesOut(**{o: counts.get(o, 0) for o in OUTCOMES})
    judged = out.kept + out.changed + out.rejected
    out.accepted_pct = round(out.kept * 100 / judged) if judged else None
    return out


async def usage(db: AsyncSession, workspace_id: uuid.UUID, days: int) -> AiUsageOut:
    since = now_utc() - dt.timedelta(days=days)
    window = (AiCall.workspace_id == workspace_id, AiCall.occurred_at >= since)
    failed = func.count().filter(AiCall.status == "failed")
    unpriced = func.count().filter(AiCall.status != "failed", AiCall.cost_usd.is_(None))
    paid = AiCall.origin != "test"
    cost = func.coalesce(func.sum(AiCall.cost_usd), 0)

    jobs = (
        await db.execute(
            select(
                AiCall.job,
                func.count(),
                failed,
                func.percentile_cont(0.5)
                .within_group(sql_cast(AiCall.latency_ms, Float))
                .filter(AiCall.status != "failed"),
                cost,
            )
            .where(*window)
            .group_by(AiCall.job)
        )
    ).all()

    each = func.jsonb_each_text(AiCall.outcomes).table_valued("key", "value").alias("o")
    decided = (
        await db.execute(
            select(AiCall.job, each.c.value, func.count())
            .select_from(AiCall)
            .join(each, literal_column("true"))
            .where(*window)
            .group_by(AiCall.job, each.c.value)
        )
    ).all()
    by_job: dict[str, dict[str, int]] = {}
    overall: dict[str, int] = {}
    for job, outcome, count in decided:
        by_job.setdefault(job, {})[outcome] = count
        overall[outcome] = overall.get(outcome, 0) + count

    models = (
        await db.execute(
            select(AiCall.model, AiCall.endpoint, func.count(), cost, unpriced)
            .where(*window)
            .group_by(AiCall.model, AiCall.endpoint)
        )
    ).all()

    row = (
        await db.execute(
            select(
                func.count(),
                failed,
                func.coalesce(func.sum(case((paid, AiCall.cost_usd))), 0),
                func.coalesce(func.sum(case((~paid, AiCall.cost_usd))), 0),
                func.coalesce(func.sum(AiCall.input_tokens), 0),
                func.coalesce(func.sum(AiCall.output_tokens), 0),
                func.coalesce(func.sum(AiCall.audio_seconds), 0.0),
                unpriced,
            ).where(*window)
        )
    ).one()
    reports = await db.scalar(
        select(func.count()).where(
            Report.workspace_id == workspace_id,
            Report.created_at >= since,
            Report.conversation_id.is_not(None),
            Report.review_status != "rejected",
        )
    )
    reports = reports or 0
    paid_cost = _dec(row[2])

    return AiUsageOut(
        days=days,
        since=since,
        totals=AiUsageTotalsOut(
            calls=row[0],
            failed=row[1],
            cost_usd=_usd(paid_cost),
            test_cost_usd=_usd(_dec(row[3])),
            input_tokens=int(row[4] or 0),
            output_tokens=int(row[5] or 0),
            audio_seconds=float(row[6] or 0),
            reports=reports,
            cost_per_report_usd=_usd(paid_cost / reports) if reports else None,
            unpriced_calls=row[7],
        ),
        outcomes=_outcomes(overall),
        jobs=[
            AiUsageJobOut(
                job=cast(Job, job),
                calls=calls,
                failed=failures,
                median_latency_ms=round(median) if median is not None else None,
                cost_usd=_usd(_dec(spent)),
                outcomes=_outcomes(by_job.get(job, {})),
            )
            for job, calls, failures, median, spent in sorted(jobs, key=lambda r: (-r[1], r[0]))
        ],
        models=[
            AiUsageModelOut(
                model=model,
                endpoint=endpoint,
                calls=calls,
                cost_usd=_usd(_dec(spent)),
                unpriced_calls=missing,
            )
            for model, endpoint, calls, spent, missing in sorted(
                models, key=lambda r: (-_dec(r[3]), -r[2])
            )
        ],
    )
