"""The OSS self-host usage view: `GET /usage` (INSTANCE-LEVEL, TOKEN-based).

ONE metering foundation for both editions: the engine now RECORDS token usage into `usage_events` (the
default local sink, `stoa.usage_sink`), so this self-host view reads the SAME token data through the SAME
BYO price map (`stoa.pricing`) the managed account meter uses — a free→paid conversion changes nothing
about how usage/cost are computed. It supersedes the old count-based `GET /brains/{id}/usage` (which
counted Events/Sources + a HEDGED rough $ guess because the engine then persisted no tokens).

INSTANCE-LEVEL, not per-brain: the engine stamps only `model_id` at the provider boundary (`brain_id` is
None on a chat rec — see `stoa.eval.usage.UsageRecord`), so a brain-scoped SUM would always be empty.
Summing all `usage_events` this period is the correct, non-empty view AND mirrors managed's account-level
meter (which sums the tenant's whole-tenant usage).

Visibility: `require_owner` — none-mode's implicit owner passes (byte-identical for a solo self-hoster),
and a multi-user team self-host scopes the instance cost view to the instance owner. No mutation, no
provider call — a pure read.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from stoa.api.deps import get_session
from stoa.auth.deps import require_owner
from stoa.models import Source
from stoa.pricing import estimate_range_usd
from stoa.usage_models import QUESTION_TASK, UsageEvent

router = APIRouter()

# The token-based guiding-estimate label — the SAME framing the managed account meter uses (both price
# the same token data through stoa.pricing). A guiding estimate from public list prices, never a bill.
_ESTIMATE_LABEL = "Estimated cost — a guiding estimate from public list prices, not a bill."


class UsageView(BaseModel):
    """The self-host usage payload the shared `UsageMeter` renders. `questions`/`documents` are exact
    counts this period; the `estimate_usd_*` band is a token-based guiding estimate via the shared price
    map (NOT the old hedged count-derived guess — the engine now persists tokens)."""
    questions: int
    documents: int
    period: str
    estimate_usd_low: float
    estimate_usd_high: float
    estimate_label: str


def _month_start() -> datetime:
    """The first instant of the current calendar month (UTC) — the inclusive period start. Mirrors the
    managed accumulator's `period_start('month')` so both hosts count the same window."""
    now = datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


@router.get("/usage", response_model=UsageView)
def get_instance_usage(
    _owner=Depends(require_owner),
    session: Session = Depends(get_session),
) -> UsageView:
    start = _month_start()
    # questions = SUM(units) for the CHAT (question) task this period — instance-wide (see the module
    # docstring: brain_id is None on a chat rec, so a brain scope would always be empty). rerank/embed
    # units (doc-count / 0) are excluded by the task filter, exactly like the managed accumulator.
    questions = int(session.execute(
        select(func.coalesce(func.sum(UsageEvent.units), 0)).where(
            UsageEvent.task == QUESTION_TASK, UsageEvent.created_at >= start)
    ).scalar_one() or 0)
    # documents = ingested Sources this period (instance-wide), filtered on `ingested_at` — the only
    # "when did it land" column a Source carries.
    documents = int(session.execute(
        select(func.count()).select_from(Source).where(
            Source.status == "ingested", Source.ingested_at >= start)
    ).scalar_one() or 0)
    # The REAL token-based $ estimate via the shared BYO price map — over the CHAT-task rows this period,
    # exactly like the managed account meter's `_metered_rows_for(SELF_SUBJECT)` (same task filter, same
    # map), so a self-hoster and a paid tenant price the SAME data identically.
    rows = [
        (int(i or 0), int(o or 0), m)
        for i, o, m in session.execute(
            select(UsageEvent.input_tokens, UsageEvent.output_tokens, UsageEvent.model_id).where(
                UsageEvent.task == QUESTION_TASK, UsageEvent.created_at >= start)
        ).all()
    ]
    low, high = estimate_range_usd(rows)
    return UsageView(
        questions=questions,
        documents=documents,
        period="month",
        estimate_usd_low=low,
        estimate_usd_high=high,
        estimate_label=_ESTIMATE_LABEL,
    )
