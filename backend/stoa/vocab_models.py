"""The self-building type/relation vocabulary: the per-brain ORM tables.

A REVERSIBLE MAPPING LAYER over the retained raw labels, never a rewrite. `Node.type`
and `Edge.relation` keep the LLM's raw free-text label; each gains a nullable FK to a per-brain
vocabulary entry (`node.canonical_type_id` / `edge.canonical_relation_id`, declared on the Node/Edge
models in stoa.models). A merge is a pointer update (`merged_into_id`) + a re-point of the affected FKs,
fully reversible — the raw label is never touched.

Four additive, brain-scoped tables (all carry the inert nullable `tenant_id` seam every brain-scoped row
carries — NULL in single-user/none-mode, so behaviour is byte-identical; it is the Tier-3 discriminator
only in the managed edition):

  * entity_type          — a canonical entity-type vocabulary entry (Person, Organization, …).
  * relation_type        — same shape, PLUS domain/range endpoint-type arrays (the disambiguation signal,
                           populated by F2 ingest — present but empty here).
  * type_merge_suggestion — the review QUEUE: one row per semantic look-alike the canonicalizer would NOT
                           auto-merge (mid-band / purely-semantic-high). F3's Health-tab consolidation card
                           reads it; nothing is applied without a human.
  * type_merge           — the applied-merge LEDGER: the lossless reversal record (which FKs were
                           re-pointed, how much usage_count moved, the loser's prior status) so `unmerge`
                           can fully restore. Also the mechanical audit trail (the who/why lives on the
                           brain-scoped Event(kind="curate") log).

Registered on the shared engine `Base` and re-imported at the bottom of stoa.models so it lands on
`Base.metadata` for `create_all` in EVERY import path (the test harness builds the schema via `create_all`
before `create_app` runs) — mirroring `stoa.usage_models`. Migration 0034 creates the same shapes on the
alembic path; `test_migrations.py` asserts the two paths converge.

STATUS is a portable String(20) with documented values ('seed' | 'approved' | 'proposed' | 'merged'),
NOT a native Postgres ENUM — matching the house convention for every status column in the engine
(Claim.status, Source.status, IngestJob.status, MaintenanceJob.status). A native ENUM would add a pg type
to CREATE/DROP and complicate the idempotent ADD-COLUMN migration + create_all convergence for zero gain.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from stoa.models import Base

# Documented status vocabulary (see module docstring for why this is a String, not a pg ENUM).
STATUS_SEED = "seed"
STATUS_APPROVED = "approved"
STATUS_PROPOSED = "proposed"
STATUS_MERGED = "merged"


class EntityType(Base):
    """One canonical entity-type vocabulary entry for a brain. `status` tracks its stability
    (seed→approved by curation; proposed by auto-accept-new; merged when aliased into another entry).
    `merged_into_id` is the reversible alias chain — resolving a type follows it to the survivor;
    a merged entry is never deleted (lossless). `usage_count` drives the ingest shortlist (F2)."""
    __tablename__ = "entity_type"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    # Inert row-scope seam (NULL + no RLS in OSS; the Tier-3 discriminator in managed). Nullable, indexed.
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    canonical_label: Mapped[str] = mapped_column(String(200), nullable=False)
    definition: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=STATUS_PROPOSED)
    # Reversible alias chain: NULL = a live survivor; set = aliased INTO another entry (this row is 'merged').
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("entity_type.id", ondelete="SET NULL"), nullable=True, index=True)
    usage_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(), nullable=True)
    # Learned deterministic aliases (normalized strings). Seeds carry NONE — only TRUE format twins ever
    # auto-alias (the very-conservative posture); semantic synonyms are only ever *suggested*. F3 may add
    # a loser's label here on an approved merge, making that merge deterministic thereafter (convergence).
    aliases: Mapped[list | None] = mapped_column(JSONB, default=list)
    # Optional, for clean RDF/JSON-LD export (F4). schema.org type term + wikidata QID; NULL when unmapped.
    schema_org_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    wikidata_qid: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RelationType(Base):
    """A canonical relation-type vocabulary entry — same shape as EntityType PLUS the typical endpoint
    types (`domain_type_ids` → `range_type_ids`), the disambiguation signal F2 uses to separate
    `Person→worksAt→Organization` from `Person→authored→Document`. Present but empty here (populated by
    F2 ingest, which canonicalizes endpoint types first)."""
    __tablename__ = "relation_type"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    canonical_label: Mapped[str] = mapped_column(String(200), nullable=False)
    definition: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=STATUS_PROPOSED)
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("relation_type.id", ondelete="SET NULL"), nullable=True, index=True)
    usage_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(), nullable=True)
    aliases: Mapped[list | None] = mapped_column(JSONB, default=list)
    schema_org_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    wikidata_qid: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Typical endpoint types — arrays of entity_type ids (bare uuid[]; not per-element FKs, mirroring the
    # engine's deliberate not-a-FK stance for soft references). NULL/empty until F2 populates them.
    domain_type_ids: Mapped[list | None] = mapped_column(ARRAY(UUID(as_uuid=True)), nullable=True)
    range_type_ids: Mapped[list | None] = mapped_column(ARRAY(UUID(as_uuid=True)), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TypeMergeSuggestion(Base):
    """The review QUEUE row: a semantic look-alike the canonicalizer would NOT auto-merge.
    `source_type_id` is the newly-created `proposed` type (the would-be loser); `target_type_id` the
    existing seed/approved entry it resembles (the would-be winner). F3's Health-tab detector groups these
    behind a recurrence floor; approving one calls `apply_type_merge(source, target)`.

    `kind` discriminates 'entity' vs 'relation', so `source_type_id`/`target_type_id` are bare uuids (they
    point at entity_type OR relation_type) — the engine's polymorphic-ref-is-a-bare-uuid pattern
    (Favorite.item_ref, Event.actor_id). Brain CASCADE cleans them up on brain delete."""
    __tablename__ = "type_merge_suggestion"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False, default="entity")  # entity | relation
    source_type_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_type_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    similarity: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")  # pending|applied|dismissed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TypeMerge(Base):
    """The applied-merge LEDGER — the lossless reversal record + mechanical audit trail. `apply_type_merge`
    writes one row capturing EXACTLY which FK-holder ids were re-pointed (`remapped_ids`), how much
    usage_count moved, and the loser's prior status, so `unmerge` restores byte-for-byte (it re-points only
    the recorded ids — never the winner's own rows). `kind` discriminates entity/relation; `loser_id`/
    `winner_id` are bare uuids for the same polymorphic reason as TypeMergeSuggestion.

    A PARTIAL UNIQUE index on `(loser_id) WHERE status='applied'` is the DB backstop for the
    double-merge race (mirrors B₁'s UNIQUE `(brain_id, seq)`): at most ONE `applied` ledger row may
    exist per loser at a time, so even absent the per-brain advisory lock (non-Postgres, or a future
    bug) a second `applied` insert raises IntegrityError instead of silently double-merging. `reversed`
    rows are EXCLUDED, so a merge→unmerge→re-merge cycle stays possible. Declared via `postgresql_where`
    so `create_all` and migration 0035 converge byte-for-byte (the favorites-index house pattern)."""
    __tablename__ = "type_merge"

    __table_args__ = (
        Index("uq_type_merge_applied_loser", "loser_id", unique=True,
              postgresql_where=text("status = 'applied'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    brain_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("brains.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False, default="entity")  # entity | relation
    loser_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    winner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    loser_prev_status: Mapped[str] = mapped_column(String(20), default=STATUS_PROPOSED)
    usage_count_moved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    remapped_ids: Mapped[list | None] = mapped_column(JSONB, default=list)   # node/edge ids re-pointed
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="applied")  # applied | reversed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
