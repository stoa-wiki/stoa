"""The engine-owned, token-based usage feed: `UsageEvent` + `units_for`.

ONE metering foundation for both the open-source and managed editions: rather than a count-based
open-source meter and a separate token-based hosted meter (two things to maintain, and a mismatch when a
free self-hoster later upgrades), the token-based `usage_events` table + the human-unit `units_for` live
HERE, in the engine. A self-hoster records into it via the engine's default local sink
(`stoa.usage_sink`); the managed edition records into the SAME table via a tenant-attributed sink. Both
meters then read the same token data through the same BYO price map (`stoa.pricing`).

`tenant_id` is INERT in the open-source engine (always NULL, no row-level security — the single-TENANT,
app-layer model) and is the per-tenant discriminator in the managed edition, where many mutually
untrusting tenants share one database. The isolation wall keys on the TABLE NAME, not on where this
class lives, so the table stays walled regardless.

`UsageEvent` registers on the SHARED engine `Base` and is re-imported at the bottom of `stoa/models.py`
so it is on `Base.metadata` for `create_all` in EVERY import path (the test harness builds the schema via
`create_all` before `create_app` runs). Migration `0031_usage_events` creates it on the alembic path.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Index, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from stoa.models import Base

if TYPE_CHECKING:
    from stoa.eval.usage import UsageRecord

# The task whose usage counts as one human "question" (the count-cap unit). Synthesis/chat = the answer.
# The managed edition's accumulator/sink import this where they consume `units_for`, so the "one
# question" unit stays a single source of truth across editions.
QUESTION_TASK = "chat"


class UsageEvent(Base):
    """One row per metered LLM call — the durable, token-based usage feed the meters render. In the
    open-source engine it is written by the default local sink (`stoa.usage_sink`) with `tenant_id=None`
    (inert); in the managed edition by a tenant-attributed sink under the armed tenant scope.

    `units` is the per-call increment in a HUMAN unit (the surprise-bill-proof "questions" model): a
    synthesis/chat call is `1` (one question); a hosted rerank is its doc-count (the natural cost driver,
    mirroring the reranker's `UsageRecord.input_tokens=len(docs)`); embeds/other stages are `0` (metered
    for attribution + the $ estimate via `input_tokens`/`output_tokens`, but not counted as a question).
    A managed "questions per month" cap sums `units` filtered to the question task, so "200
    questions/month" means 200 questions — not 200 questions + rerank doc-counts.

    WHY no FKs on `brain_id`/`identity_id`/`tenant_id` (deliberate — billing/audit durability): these are
    BARE nullable uuids, NOT foreign keys. Billing + attribution records must OUTLIVE the brain or
    collaborator they describe — deleting a shared brain (or a departed collaborator) must not
    CASCADE-erase the usage history.
    """

    __tablename__ = "usage_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Row-scope key: NULL + inert in the open-source engine (single-TENANT, app-layer — no row-level
    # security). In the managed edition it is the per-tenant discriminator. Matching the engine content
    # tables (brains/sources): nullable in the model, indexed.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    # The brain the call served (bare uuid, no FK — billing outlives brain deletion). None when unknown
    # (the OSS engine stamps only model_id at the provider boundary — see the module docstring).
    brain_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    # The ACTOR — the identity that triggered the call (a collaborator's id on a shared brain). Bare uuid
    # (no FK — the record survives a departed collaborator). None when unresolved (attribution best-effort).
    identity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    task: Mapped[str] = mapped_column(String(40), nullable=False)  # "chat"|"rerank"|"embed"|"extract"|…
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        # The managed accumulator's hot query: SUM(units) for (tenant, [actor,] period). Index the shape.
        Index("ix_usage_events_tenant_identity_created", "tenant_id", "identity_id", "created_at"),
    )


def units_for(rec: "UsageRecord") -> int:
    """The human-unit increment for a record: 1 per question (chat/synthesis), the doc-count for a hosted
    rerank (mirrors the reranker's `UsageRecord.input_tokens=len(docs)`), 0 for every other stage (metered
    for attribution/$-estimate, not counted as a question). Duck-typed on `rec.task`/`rec.input_tokens`
    so this module needs no import of `stoa.eval.usage` (keeps the models import graph acyclic)."""
    if rec.task == QUESTION_TASK:
        return 1
    if rec.task == "rerank":
        return int(rec.input_tokens or 0)  # the reranker set input_tokens=len(docs) for a rerank record
    return 0
