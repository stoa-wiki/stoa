from __future__ import annotations

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean, Computed, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
    func, text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class Base(DeclarativeBase):
    pass


class Brain(Base):
    __tablename__ = "brains"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    conventions: Mapped[str] = mapped_column(Text, default="")  # per-brain schema/conventions doc
    # Per-brain pinned embedder. Stamped at creation from the instance default; changed
    # only via an explicit re-embed migration. embed_dim is stamped eagerly at creation when the
    # model's dimension is known from metadata, else left None and learned lazily on first embed
    # (some local embedders aren't catalogued).
    embed_model_id: Mapped[str] = mapped_column(String(200), default="")
    embed_dim: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Sparse per-task inference-model overrides (JSONB: {task: "provider/model"}). Only the tasks
    # this brain overrides; unset tasks fall through to the live instance default. Does NOT include
    # the embedder (that's pinned via embed_model_id and changed only by re-embed).
    task_model_overrides: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Optional per-brain reranker model (litellm provider/model string, or "local/<name>" for the
    # bundled FlashRank backend). "" = no reranker (off). A cross-encoder — NOT a Task — so it has
    # its own column (like the embedder), not an entry in task_model_overrides. Freely changeable
    # (no re-index, unlike the embedder).
    reranker_model_id: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Ownership seam. Nullable + dormant: NULL = local/no-auth. Stamped on creation once auth
    # is on; a row-level-security policy can key on it. Non-breaking for existing brains.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True)
    # Optional row-scope key: nullable, NULL by default → single-user behavior is byte-identical.
    # A row-level-security policy on brains/identities is deliberately NOT applied (these tables are
    # read before a scope is resolved); the column is used only for attribution + scoped listing.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    # MCP write posture. False (default) = agent writes via MCP stage for human review;
    # True = auto-commit (owner opt-in, set only via the owner-only endpoint + confirm modal; the
    # agent can NEVER set this or override it via a tool param — the load-bearing security invariant).
    auto_write: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # Maintenance (lint/prune) sharing posture. False (default) = OWNER-ONLY: only the brain owner may
    # run the on-demand maintenance review; True = a WRITE-grantee may also run it. Mirrors auto_write
    # EXACTLY (owner opt-in, set only via the owner-only endpoint; the agent can NEVER set it via a tool
    # param — the same load-bearing security invariant). Additive + inert for single-user (NULL-owner)
    # brains, where the implicit owner is always the caller.
    curation_shared: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # Per-stage model-editing sharing posture. False (default) = OWNER-ONLY: only the brain owner
    # may change the per-stage inference models (PUT /brains/{id}/models); True = a WRITE-grantee may too.
    # Mirrors curation_shared / auto_write EXACTLY (owner opt-in, set only via the owner-only endpoint; the
    # agent can NEVER set it via a tool param — the same load-bearing security invariant). Additive + inert
    # for single-user (NULL-owner) brains, where the implicit owner is always the caller.
    models_shared: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # Per-embedder auto-calibration store (JSONB, nullable). Set best-effort at brain creation (and
    # re-derived on bundle import — never trusted from the bundle): the semantic-cosine knobs
    # {suggest_sim, high_sim, contradiction_max_distance, separable} auto-derived for this brain's PINNED
    # embedder, since cosine geometry is per-embedder (Titan's 0.18/0.92/0.80 mean something different on
    # bge-small/OpenAI). NULL (existing brains + the default Titan user + the `fake` test provider) ⇒ fall
    # back to global Settings — byte-identical, zero regression. Read per-brain-with-fallback at runtime by
    # reconcile (contradiction_max_distance) + vocab canonicalization (suggest_sim/high_sim). See
    # stoa.calibration.
    calibrated_thresholds: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


class InstanceSettings(Base):
    """Instance-global settings — a SINGLE row (id always 1). Holds the operator-chosen default
    provider, its credentials (redacted when served — see settings_store.redacted_view), and the
    instance-default per-task model map. Env vars seed first boot; this row overrides them once
    written (settings_store.effective_settings). Empty string = unset (falls back to env)."""
    __tablename__ = "instance_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    llm_provider: Mapped[str] = mapped_column(String(20), default="")
    openai_api_key: Mapped[str] = mapped_column(Text, default="")
    anthropic_api_key: Mapped[str] = mapped_column(Text, default="")
    google_api_key: Mapped[str] = mapped_column(Text, default="")
    bedrock_api_key: Mapped[str] = mapped_column(Text, default="")
    ollama_base_url: Mapped[str] = mapped_column(Text, default="")
    aws_region: Mapped[str] = mapped_column(String(50), default="")
    model_describe: Mapped[str] = mapped_column(Text, default="")
    model_extract: Mapped[str] = mapped_column(Text, default="")
    model_reconcile: Mapped[str] = mapped_column(Text, default="")
    model_chat: Mapped[str] = mapped_column(Text, default="")
    model_embed: Mapped[str] = mapped_column(Text, default="")
    model_reranker: Mapped[str] = mapped_column(Text, default="")
    # Onboarding: the instance-level "first-run walkthrough finished" flag, used when auth is OFF
    # (single-user local — one user per instance, so a per-instance server bit survives a cache clear /
    # browser switch). When auth is ON the flag lives per-person on Identity.onboarding_completed.
    onboarding_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Source(Base):
    __tablename__ = "sources"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    context_note: Mapped[str] = mapped_column(Text, default="")
    # Human-facing one-line description: user-provided (which also steers ingestion via
    # context_note) or auto-generated by the DESCRIBE stage. Distinct from context_note, which
    # is the raw steering text. Populated for every source.
    description: Mapped[str] = mapped_column(Text, default="")
    storage_uri: Mapped[str] = mapped_column(Text, nullable=False)          # immutable raw file
    converted_md_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    denoised_md_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    denoise_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Which identity uploaded this source (the added_by attribution stamp). Nullable:
    # none-mode/solo brains + pre-existing sources have no uploader → the UI degrades to "you".
    # Claims/edges attribute via their existing source_id → this column; no new column on them.
    added_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True)
    # The ingest-inferred document genre: one of stoa.ingest.genre.Genre's values
    # (transcript|email|spec|summary|narrative|chat|reference|other). Set by the DESCRIBE stage;
    # fed to extraction as soft guidance; aligned to the eval `content_type` benchmark axis.
    content_type: Mapped[str] = mapped_column(String(100), default="")
    status: Mapped[str] = mapped_column(String(30), default="pending")
    ingested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When status == "review", the proposed write plan + chunk texts are staged here so the
    # user can Approve (commit) or Discard. Cleared once committed.
    staged_plan: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


class Chunk(Base):
    __tablename__ = "chunks"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    # Contextual Retrieval: the contextualized string actually embedded + FTS-indexed
    # (context_block + clean text). NULL ⇒ fall back to `text` (existing brains; skipped blurbs).
    embed_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The LLM situating blurb alone (the only non-deterministic artifact; persisted for the bundle).
    context: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(), nullable=True)
    # DB-generated FTS vector over COALESCE(embed_text, text) — so the lexical arm indexes the
    # contextual prefix when present, else the clean text (migration 0013).
    textsearch: Mapped[str | None] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', COALESCE(embed_text, text))", persisted=True),
        nullable=True)


class Node(Base):
    __tablename__ = "nodes"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    type: Mapped[str] = mapped_column(String(50), default="entity")   # RAW LLM label (never overwritten)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    aliases: Mapped[list | None] = mapped_column(JSONB, default=list)
    summary: Mapped[str] = mapped_column(Text, default="")
    embedding: Mapped[list[float] | None] = mapped_column(Vector(), nullable=True)
    # The canonical entity-type mapping FK. Nullable + additive — a single-user upgrade
    # is non-breaking and legacy nodes keep working (raw `type` above is the source of truth; this FK is
    # backfilled lazily on next ingest). SET NULL on type delete; a MERGE re-points this (reversibly), the
    # raw `type` never changes. See stoa.vocab.
    canonical_type_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("entity_type.id", ondelete="SET NULL"), nullable=True, index=True)


class Edge(Base):
    __tablename__ = "edges"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    src_node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), index=True)
    dst_node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), index=True)
    relation: Mapped[str] = mapped_column(String(200), nullable=False)   # RAW LLM label (never overwritten)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"), nullable=True)
    # The canonical relation-type mapping FK. Nullable + additive (mirrors
    # Node.canonical_type_id); the raw `relation` above stays the source of truth. See stoa.vocab.
    canonical_relation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("relation_type.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Claim(Base):
    __tablename__ = "claims"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("nodes.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sources.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="active")  # active | superseded
    contradicts: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("claims.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The claim that REPLACED this one when it was superseded (knowledge-decision attribution).
    # Nullable self-FK: NULL for active claims + legacy rows → single-user byte-identical. SET NULL on
    # delete so a historical supersede link survives if the newer claim is later removed. Carries into
    # the portable bundle (claim ids survive import). The WHO/WHY of the decision lives on the
    # brain-scoped Event(kind="curate") log (approach A), not here.
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("claims.id", ondelete="SET NULL"), nullable=True)
    # Verbatim source-span provenance + the deterministic faithfulness gate.
    # chunk_id — the passage this claim was extracted from (nullable FK → chunks.id, SET NULL, indexed);
    #   NULL for legacy claims, claims whose quote couldn't be located, and imported claims (chunks are a
    #   re-derived cache with fresh ids, so the FK is brain-scoped away on import — see bundle/importer.py).
    # source_quote — the exact verbatim substring the extractor copied from that chunk (what supports the
    #   claim); quote_start/quote_end — char offsets of the located span within Chunk.text.
    # source_verified — the faithfulness verdict: True when the quote was located (exact or fuzzy), False
    #   when it could NOT be located (a likely fabrication → surfaced in review, never silently
    #   dropped/trusted). Nullable + server_default true so an ADDITIVE, NULL-safe upgrade leaves legacy
    #   claims verified (they predate the gate; not flagged). All five columns travel in the bundle.
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("chunks.id", ondelete="SET NULL"), nullable=True, index=True)
    source_quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    quote_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_verified: Mapped[bool | None] = mapped_column(
        Boolean, nullable=True, server_default="true")
    # Bitemporal-lite valid-time — the real-world interval a claim is true, as the
    # source EXPLICITLY states it (never inferred). All three are NULL for the vast majority of claims
    # (no explicit date) + all legacy/imported claims → the reconcile CONTRADICTS branch then degrades to
    # today's supersede (byte-identical). valid_from/valid_to are timestamptz (NULL valid_to = open/
    # ongoing/unknown-end); valid_precision ∈ {year|month|day|datetime} records the stated granularity so
    # the interval logic (stoa.ingest.valid_time) expands a coarse endpoint to its full unit. Deliberately
    # NO range type + NO GiST exclusion constraint: multi-valued attributes legitimately overlap, so
    # overlap MUST be legal. All three travel in the bundle + repository_copy.
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_precision: Mapped[str | None] = mapped_column(Text, nullable=True)


class Page(Base):
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("brain_id", "path", name="uq_pages_brain_path"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    path: Mapped[str] = mapped_column(String(500), nullable=False)
    kind: Mapped[str] = mapped_column(String(50), default="entity")
    body: Mapped[str] = mapped_column(Text, default="")
    embedding: Mapped[list[float] | None] = mapped_column(Vector(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PageLink(Base):
    __tablename__ = "page_links"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    src_page_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"), index=True)
    target_path: Mapped[str] = mapped_column(String(500), nullable=False)
    resolved_page_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pages.id", ondelete="SET NULL"), nullable=True)


class MaintenanceJob(Base):
    __tablename__ = "maintenance_jobs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)   # lint | prune
    mode: Mapped[str] = mapped_column(String(20), default="interactive")  # auto | interactive
    status: Mapped[str] = mapped_column(String(30), default="pending")
    findings: Mapped[dict | None] = mapped_column(JSONB, default=dict)
    applied_changes: Mapped[dict | None] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IngestJob(Base):
    """Tracks one background ingestion run (analyze / commit / reanalyze) so the long
    pipeline can run after the HTTP response returns and the frontend can poll progress.

    Progress (stage/step_i/step_n/detail) is written by a ProgressReporter in its OWN
    short transaction so a polling request on a separate session sees it mid-run. On
    completion `result` holds the IngestOut-shaped digest; on failure `error_detail`
    carries a user-facing message."""
    __tablename__ = "ingest_jobs"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    # nullable: the analyze job creates its Source row mid-run, set once it exists
    source_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)   # analyze | commit | reanalyze | reembed
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|running|retrying|done|error
    stage: Mapped[str] = mapped_column(String(40), default="")      # canonical stage id (ingest.stages)
    step_i: Mapped[int] = mapped_column(Integer, default=0)         # sub-progress numerator
    step_n: Mapped[int] = mapped_column(Integer, default=0)         # sub-progress denominator (0 = none)
    detail: Mapped[str] = mapped_column(Text, default="")           # human label, e.g. "checking claim 3/12"
    result: Mapped[dict | None] = mapped_column(JSONB, nullable=True)   # IngestOut digest on done
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    # --- resilience: retry + checkpoint + multi-instance ownership (migration 0007) ---
    attempts: Mapped[int] = mapped_column(Integer, default=0)            # attempts so far
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)        # auto-retry ceiling
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)                          # when the next retry is due
    job_input: Mapped[dict | None] = mapped_column(JSONB, nullable=True) # re-run params (no re-upload)
    checkpoint: Mapped[dict | None] = mapped_column(JSONB, nullable=True)# {completed:[...], outputs:{stage:key}}
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)                          # liveness ping from running worker
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Event(Base):
    __tablename__ = "events"
    # B₁ tamper/deletion-evident seal: a UNIQUE (brain_id, seq) — expressed as a unique INDEX so the
    # create_all path (model) and the 0033 migration (`CREATE UNIQUE INDEX IF NOT EXISTS`) converge
    # byte-for-byte. It is BOTH the gap/dup detector AND the concurrency backstop: two events racing for
    # the same brain that both try to claim the same seq → the loser's INSERT raises IntegrityError
    # (never a silent fork). `seq` is nullable, and SQL treats NULLs as DISTINCT, so any number of
    # pre-seal legacy rows (seq NULL) coexist without violating it — the single-user upgrade stays
    # non-breaking. See stoa.events for the append serialization (per-brain advisory lock).
    __table_args__ = (
        Index("uq_events_brain_seq", "brain_id", "seq", unique=True),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    # WHO performed the action (attribution on a SHARED brain — can't tell who asked otherwise).
    # A PLAIN nullable UUID, NOT a foreign key (mirrors api_tokens.brain_scope's deliberate not-a-FK
    # stance): a deleted identity must not cascade-delete or block a historical log row. NULL =
    # none-mode (no real actor) or a legacy row written before this column existed.
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    kind: Mapped[str] = mapped_column(String(30), nullable=False)   # ingest | query | lint | prune | curate | fileback
    summary: Mapped[str] = mapped_column(Text, default="")
    # --- B₁ tamper/deletion-evident hash-chain (migration 0033; see stoa.events) ---
    # Per-brain monotonic sequence (genesis = 0). Nullable so an ADDITIVE, NULL-safe upgrade of an
    # existing brain is non-breaking: pre-migration rows keep seq NULL and are treated as a defined
    # "pre-seal" segment by verify_chain (never a break). Every NEW event is sealed by stoa.events
    # (the record_event helper + a before_flush backstop), so a fresh chain starts at seq 0.
    seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # prev_hash = the prior sealed entry's entry_hash (NULL at genesis / first sealed row after a legacy
    # segment). entry_hash = sha256(canonical(seq, ts, kind, summary, prev_hash)) — NOT brain_id/actor_id
    # (the chain is already per-brain and the importer rewrites both on an honest transfer; see
    # stoa.events). Both are computed IN the insert transaction and NEVER recomputed/rewritten on a
    # historical row.
    prev_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entry_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Conversation(Base):
    """One lightweight chat thread in a brain. Groups a run of Messages so the app can
    show a threads-history sidebar and carry earlier turns of THIS conversation forward. Brain-scoped
    content (CASCADE from brains) carrying the same inert, nullable tenant_id/owner_id seam every
    brain-scoped row carries — NULL in single-user/none-mode, so behavior is byte-identical."""
    __tablename__ = "conversations"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    # Who owns this thread (mirrors Brain.owner_id): SET NULL on identity delete so an orphaned
    # thread survives. Nullable + inert in none-mode.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(300), default="")
    # Bounded, LLM-maintained scratchpad summarizing the thread so far (populated by a later task);
    # empty until then.
    working_context: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Message(Base):
    """One turn (user | assistant) within a Conversation. CASCADE from its conversation
    (deleting a thread drops its turns) AND from its brain. brain_id is denormalized so retrieval/RLS
    never joins back through conversations. owner_id here is a PLAIN denormalized UUID (no FK — mirrors
    events.actor_id): a message is owned via its conversation, and a deleted identity must not cascade
    or block a historical turn."""
    __tablename__ = "messages"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    role: Mapped[str] = mapped_column(String(12), nullable=False)   # user | assistant
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # Reopened-provenance: the ASSISTANT turn's SourceProvenance list — a list of plain dicts
    # {n:[int], source_id, source_title, brain_name, brain_id, stoa_url} — so a reopened thread can
    # render clickable [n] citations + a Sources block (the SAME provenance the live `done` payload
    # carries). NULL for user turns AND legacy rows (pre-0029). Display-only: deep-links to the caller's
    # OWN already-visibility-scoped retrieved content — never re-fed into retrieval/context (firewall),
    # so no RLS/tenancy change (same brain-scoped `messages` table). Mirrors the JSONB seam other tables
    # use (e.g. MaintenanceJob.findings / IngestJob.job_input).
    sources: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Identity(Base):
    """A known person. `id` is the owner_id value used everywhere. `subject` is the IdP's stable
    opaque id (the real key); `email` is the human-friendly invite/display label. In `none` mode a
    single fixed implicit-owner row represents 'the operator'. stoa stores NO credential here."""
    __tablename__ = "identities"
    # DB-enforced invariant (defense-in-depth alongside the bootstrap count-check): a partial unique
    # index permits at most ONE is_owner=true row (unlimited is_owner=false), so two racing
    # first-logins cannot both become owner — the loser's insert raises IntegrityError.
    __table_args__ = (
        Index("uq_identities_single_owner", "is_owner", unique=True,
              postgresql_where=text("is_owner = true")),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    # Optional row-scope key: nullable, NULL by default → single-user behavior is byte-identical.
    # A row-level-security policy on brains/identities is deliberately NOT applied (these tables are
    # read before a scope is resolved); the column is used only for attribution + scoped listing.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    subject: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    email: Mapped[str] = mapped_column(String(320), default="")
    display_name: Mapped[str] = mapped_column(String(200), default="")
    is_owner: Mapped[bool] = mapped_column(Boolean, default=False)  # the instance owner/admin
    # Onboarding: this person finished the first-run walkthrough. Server-side (not localStorage)
    # so it follows the user across devices/browsers/incognito — never re-annoys them after a cache
    # clear (the industry standard for in-app onboarding behind a login). Auth-off instances use
    # InstanceSettings.onboarding_completed instead (one user per instance).
    onboarding_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    # C3 group-sharing: the caller's IdP/OIDC group-membership SNAPSHOT, written at each login
    # (repository_auth.set_identity_groups, via the OIDC callback — the single write-point). A PG
    # TEXT[] (NOT comma-delimited: a group name may itself contain commas), default empty. Read back
    # at identity resolution and freshness-filtered (fresh_groups) before it can grant any brain
    # access. `groups_stamped_at` is set to now() on every snapshot write; a NULL stamp / a stamp older
    # than auth_groups_max_age_seconds ⇒ groups treated EMPTY (the freshness gate). Inert + empty for
    # every non-group deployment, so the default-off path is byte-identical.
    groups: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'"))
    groups_stamped_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BrainGroupGrant(Base):
    """C3: a share to an IdP/OIDC GROUP NAME (not an individual identity). Any caller whose login-fresh
    group membership includes `group_name` gets `role` on `brain_id`. Lives entirely in the BrainGrant
    read/write plane — it NEVER touches is_owner, ownership, or tenant derivation.

    `tenant_id` is the brain OWNER's home tenant (NULL on OSS single-tenant; NO FK — mirrors
    BrainGrant.tenant_id). It is LOAD-BEARING for the managed tenant wall: the access-check matches it
    EXPLICITLY (IS NULL for a NULL caller, else = caller_tenant — never `= NULL`), so a caller in
    tenant B can't reach a tenant-A brain's identically-named group grant. It is a Tier-2 table stamped
    EXPLICITLY at creation (the managed before_flush stamper skips Tier-2), so it is set from the brain
    owner's identities.tenant_id, not inferred.

    Uniqueness needs TWO partial unique indexes because SQL treats NULLs as DISTINCT (a plain composite
    UNIQUE would not dedup NULL-tenant rows): one for tenant_id IS NOT NULL keyed on
    (tenant_id, brain_id, group_name), one for tenant_id IS NULL keyed on (brain_id, group_name). Both
    are expressible via create_all (postgresql_where) so the create_all + migration 0039 paths
    converge byte-for-byte (mirrors Favorite)."""
    __tablename__ = "brain_group_grants"
    __table_args__ = (
        Index("uq_group_grant_tenant_brain_group", "tenant_id", "brain_id", "group_name",
              unique=True, postgresql_where=text("tenant_id IS NOT NULL")),
        Index("uq_group_grant_brain_group", "brain_id", "group_name",
              unique=True, postgresql_where=text("tenant_id IS NULL")),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Brain owner's home tenant (NULL on OSS). NO FK — mirrors BrainGrant.tenant_id (a since-deleted
    # tenant must not cascade/block a grant row). Stamped explicitly at creation. Standalone-indexed:
    # the tenant seam every brain-scoped table carries so a future RLS layer matches ONE column, no join
    # (drift-guarded by tests/test_tenant_id_columns.py); also serves the per-request group-match filter.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    # Stored VERBATIM (casing preserved); compared case-INSENSITIVELY at authorization time (Federate
    # group mappers are case-insensitive — a case-sensitive match silently denies real members).
    group_name: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False, server_default="read")  # read | write
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BrainGrant(Base):
    """A share: identity may access brain at role (read|write). Owner is implicitly write on own
    brains and is not represented here."""
    __tablename__ = "brain_grants"
    __table_args__ = (UniqueConstraint("brain_id", "identity_id", name="uq_grant_brain_identity"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    brain_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    identity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(10), default="read")  # read | write
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IdentityLogin(Base):
    """A provider login bound to an identity — the many-logins-to-one-person map enabling
    account-linking (same human via Google or GitHub = one identity). (provider, subject) is the
    IdP's stable cryptographic assertion (never the mutable email); the UNIQUE constraint on it makes
    "this exact provider login" resolve to exactly one identity. Linking a NEW provider to an EXISTING
    identity is gated on a VERIFIED email match only — see stoa.auth.linking (account-takeover guard)."""
    __tablename__ = "identity_logins"
    __table_args__ = (UniqueConstraint("provider", "subject", name="uq_login_provider_subject"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    identity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("identities.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ApiToken(Base):
    """A programmatic token (CLI/MCP). Only the SHA-256 HASH is stored — never the token. A
    revocable capability, not a credential."""
    __tablename__ = "api_tokens"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    identity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    prefix: Mapped[str] = mapped_column(String(20), default="stoa_pat")
    last4: Mapped[str] = mapped_column(String(8), default="")
    name: Mapped[str] = mapped_column(String(120), default="")
    scope: Mapped[str] = mapped_column(String(10), default="read")   # read | write
    brain_scope: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True)  # None = all the identity's brains; else one brain id.
    # Intentionally NOT a FK: a token scoped to a since-deleted brain simply dangles (deny) — don't "fix" into a FK.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # OAuth AS: an OAuth-issued token is an ApiToken with a consent-flow provenance.
    # kind distinguishes a hand-minted PAT from OAuth access/refresh tokens. Existing PATs
    # default to "pat" (server_default) so this migration is non-breaking.
    kind: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pat")  # pat | oauth_access | oauth_refresh
    client_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # the OAuth client that holds it
    oauth_resource: Mapped[str | None] = mapped_column(Text, nullable=True)   # RFC 8707 audience the token is bound to
    refresh_parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("api_tokens.id", ondelete="CASCADE"), nullable=True)  # access->refresh lineage
    # The refresh-token FAMILY (RFC 6819 §5.2.2.3): all refresh+access tokens
    # descended from ONE original grant share it, so a detected replay can revoke the whole lineage
    # in a single UPDATE (revoke-family-on-replay). NULL for hand-minted PATs (kind "pat"); stamped
    # on every OAuth-issued token. Not a FK — it names a lineage, not a row.
    family_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)


class OAuthClient(Base):
    """A registered OAuth client (DCR-registered or operator-set static). client_secret is stored
    only as a SHA-256 hash. owner_id is the isolation-seam anchor (who registered it); null in
    single-owner mode."""
    __tablename__ = "oauth_clients"
    client_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_secret_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    redirect_uris: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    token_endpoint_auth_method: Mapped[str] = mapped_column(String(40), default="client_secret_post")
    grant_types: Mapped[list] = mapped_column(JSONB, default=list)
    response_types: Mapped[list] = mapped_column(JSONB, default=list)
    scope: Mapped[str] = mapped_column(Text, default="")
    client_name: Mapped[str] = mapped_column(String(255), default="")
    client_uri: Mapped[str] = mapped_column(Text, default="")
    logo_uri: Mapped[str] = mapped_column(Text, default="")
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True)
    client_id_issued_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    client_secret_expires_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OAuthAuthorizationCode(Base):
    """A short-lived authorization code. Stored by SHA-256 hash; single-use (consumed_at)."""
    __tablename__ = "oauth_authorization_codes"
    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), ForeignKey("oauth_clients.client_id", ondelete="CASCADE"), index=True)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("identities.id", ondelete="CASCADE"), nullable=True)
    redirect_uri: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(Text, default="")
    resource: Mapped[str | None] = mapped_column(Text, nullable=True)
    code_challenge: Mapped[str] = mapped_column(Text, nullable=False)
    code_challenge_method: Mapped[str] = mapped_column(String(10), default="S256")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OAuthConsent(Base):
    """A per-(owner, client) consent record — the confused-deputy defense + the 'connected apps'
    list. A new client always sees the full consent screen; an already-consented client may skip it."""
    __tablename__ = "oauth_consents"
    __table_args__ = (UniqueConstraint("owner_id", "client_id", name="uq_consent_owner_client"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("identities.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[str] = mapped_column(String(64), ForeignKey("oauth_clients.client_id", ondelete="CASCADE"), index=True)
    scope: Mapped[str] = mapped_column(Text, default="")
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Favorite(Base):
    """A user's starred Library item — a page, concept/entity (Node), or source. Keyed on
    the OWNER when auth is on (owner_id = the identity that starred it), else brain-scoped in
    none-mode (owner_id NULL — the implicit local owner). The item is named by (item_type, item_ref):
      • page    → item_ref = the page path (unique per brain),
      • concept → item_ref = the Node id (uuid as str),
      • source  → item_ref = the Source id (uuid as str).
    A non-FK item_ref (a string) keeps favorites decoupled from the item tables: a favorite for a
    since-deleted item simply dangles and is filtered out on read (never a broken join). Two PARTIAL
    unique indexes make the toggle idempotent (star = insert, unstar = delete) in every mode: SQL
    treats NULLs as distinct, so a plain composite UNIQUE would NOT stop two none-mode (owner_id NULL)
    rows for the same item — hence a NOT-NULL index keyed on (owner_id, brain_id, item_type, item_ref)
    AND a NULL index keyed on (brain_id, item_type, item_ref). Both are expressible via create_all
    (postgresql_where) so the create_all + migration 0021 paths converge exactly."""
    __tablename__ = "favorites"
    __table_args__ = (
        Index("uq_favorite_owner_item", "owner_id", "brain_id", "item_type", "item_ref",
              unique=True, postgresql_where=text("owner_id IS NOT NULL")),
        Index("uq_favorite_none_item", "brain_id", "item_type", "item_ref",
              unique=True, postgresql_where=text("owner_id IS NULL")),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    # Nullable: NULL = none-mode implicit local owner (brain-scoped); else the authed identity.
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("identities.id", ondelete="CASCADE"), nullable=True, index=True)
    brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("brains.id", ondelete="CASCADE"), index=True, nullable=False)
    # Optional row-scope key: nullable + denormalized on each brain-scoped table so a row-level
    # security policy can filter on one indexed column with no join. NULL and inert unless multi-user
    # auth is configured — single-user behavior is byte-identical.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    item_type: Mapped[str] = mapped_column(String(20), nullable=False)   # page | concept | source
    item_ref: Mapped[str] = mapped_column(String(500), nullable=False)   # path or uuid-as-str
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuthAuditLog(Base):
    """Append-only log of the stoa-owned auth events the IdP can't see: token mint/revoke, OAuth
    client register/disable, consent grant/revoke, grant add/remove, identity link/merge, login.
    Accountability/forensics for multi-user deployments. NEVER stores a raw token — only a
    redacted descriptor (ids / last4 / scope / client_id)."""
    __tablename__ = "auth_audit_log"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True)
    event: Mapped[str] = mapped_column(String(60), nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="")
    # clock_timestamp() (true wall-clock at INSERT), NOT now()/transaction_timestamp: several audit
    # events can be written inside ONE transaction (e.g. a flow that grants consent AND mints a code),
    # and now() would stamp them all identically → a non-deterministic order. clock_timestamp advances
    # per-row so the append-only log stays correctly orderable newest-first even within a transaction.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp(), index=True)


# ── Token-based usage feed (the metering foundation) ─────────────────────────────────────────────────
# `UsageEvent` (+ `units_for`) is authored in stoa.usage_models, but imported HERE so it registers on
# `Base.metadata` in EVERY import path: the test harness (and a fresh DB) builds the schema via
# `create_all` BEFORE `create_app` runs, so the class must be registered by importing `stoa.models`
# alone — not only when the sink module is imported. Placed at the bottom (after Base + all engine tables
# are defined) to avoid a circular import. The managed edition walls this SAME table by NAME (Tier-3), so
# the engine owning the model definition does not weaken the tenant wall (see stoa/usage_models.py).
from stoa.usage_models import UsageEvent, units_for  # noqa: E402,F401  (register on Base.metadata)

# Self-building vocabulary tables. Imported HERE (after Base + Node/Edge are defined,
# whose canonical_*_id FKs target entity_type/relation_type by string name) so the four vocab tables land
# on `Base.metadata` in EVERY import path — the test harness + a fresh DB build the schema via `create_all`
# from `import stoa.models` alone. Mirrors the UsageEvent registration above. Migration 0034 is the
# alembic-path equivalent; test_migrations.py asserts the two converge.
from stoa.vocab_models import (  # noqa: E402,F401  (register on Base.metadata)
    EntityType, RelationType, TypeMerge, TypeMergeSuggestion,
)

# B₁ tamper-evident seal: importing stoa.events HERE registers the before_flush backstop
# (_seal_new_events) on the Session class in EVERY import path — so a raw Event(...) added without the
# record_event helper is still sealed at flush, and the seal can't be bypassed by forgetting the helper.
from stoa import events as _events  # noqa: E402,F401  (register the before_flush seal listener)
