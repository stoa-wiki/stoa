from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


# --- LLM extraction output (stage 5) ---
class ExtractedEntity(BaseModel):
    name: str
    type: str = "entity"
    summary: str = ""


class ExtractedRelationship(BaseModel):
    source: str          # entity name
    target: str          # entity name
    relation: str


class ExtractedClaim(BaseModel):
    entity: str          # entity name this claim is about
    text: str
    # The exact verbatim substring from the chunk that supports this claim,
    # emitted when the `extraction_span` toggle is on. "" when the model omitted it or the toggle is
    # off — the faithfulness gate then has nothing to verify (source_verified stays the default).
    quote: str = ""
    # Bitemporal-lite: the real-world validity the source EXPLICITLY states, emitted
    # when the `extraction_valid_time` toggle is on. Raw ISO strings (YYYY | YYYY-MM | YYYY-MM-DD | full
    # datetime) or None — EXPLICIT-ONLY (a relative/vague date → None, never inferred). Parsed +
    # granularity-derived by stoa.ingest.valid_time in reconcile; None (the default) → the claim is
    # undated and the reconcile branch degrades to today's supersede behavior.
    valid_from: str | None = None
    valid_to: str | None = None
    valid_precision: str | None = None


class ExtractionResult(BaseModel):
    entities: list[ExtractedEntity] = Field(default_factory=list)
    relationships: list[ExtractedRelationship] = Field(default_factory=list)
    claims: list[ExtractedClaim] = Field(default_factory=list)


# --- chunking (stage 4) ---
class ChunkText(BaseModel):
    text: str
    ordinal: int
    section: str = ""    # markdown heading breadcrumb (deterministic; set by the chunker)
    context: str = ""    # LLM situating blurb (set by the CONTEXTUALIZE stage; "" = none)


# --- reconciliation output / write plan (stage 6) ---
class NodeCandidate(BaseModel):
    """A vector-similar existing node offered as a possible merge target for an extracted
    entity. score = pgvector cosine distance (smaller = more similar)."""
    node_id: uuid.UUID
    name: str
    summary: str = ""
    score: float


class ReconciledNode(BaseModel):
    name: str
    type: str
    summary: str = ""
    existing_id: uuid.UUID | None = None   # None => create new
    # Fuzzy (vector) merge candidates for review. existing_id is set ONLY by an exact
    # name/alias match — never from a candidate — so exact merges and fuzzy suggestions
    # stay distinguishable. suggested_existing_id is the top candidate when it's within the
    # auto-accept threshold (pre-selected as "will merge" in review, still reversible).
    candidates: list[NodeCandidate] = Field(default_factory=list)
    suggested_existing_id: uuid.UUID | None = None
    # Part A: the analyze-time entity embedding (name + summary), frozen here in review
    # mode so commit + the live preview reuse it verbatim instead of re-embedding — zero extra LLM,
    # and (embeddings being deterministic for a fixed model+text) byte-identical to a recompute.
    # None in auto-ingest mode (no fuzzy work runs), where commit falls back to embedding at write
    # time. staged_plan is JSONB, so this rides along with NO DB migration.
    embedding: list[float] | None = None


class PlannedClaim(BaseModel):
    entity_name: str
    text: str
    contradicts_existing_id: uuid.UUID | None = None
    # The extractor's verbatim source quote, threaded from ExtractedClaim through
    # reconcile so it survives the review-mode staged plan (JSONB) and reaches _commit, where the
    # deterministic faithfulness gate locates it in the source chunk + stamps the claim's span.
    source_quote: str = ""
    # The PARSED, granularity-normalized real-world validity (reconcile resolves the
    # raw ExtractedClaim strings via stoa.ingest.valid_time.resolve_validity). datetimes serialize to ISO
    # in the review-mode staged plan (JSONB) and round-trip via model_validate. None ⇒ undated; _commit
    # both STORES these on every claim (for the timeline) AND feeds them to the CONTRADICTS decision.
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    valid_precision: str | None = None


class PlannedEdge(BaseModel):
    source_name: str
    target_name: str
    relation: str


class WritePlan(BaseModel):
    nodes: list[ReconciledNode] = Field(default_factory=list)
    edges: list[PlannedEdge] = Field(default_factory=list)
    claims: list[PlannedClaim] = Field(default_factory=list)


# --- page rendering (stage 7) ---
class PageDraft(BaseModel):
    path: str
    kind: str
    body: str


# --- digest / result (stage 9) ---
class IngestDigest(BaseModel):
    new_entities: int = 0
    updated_entities: int = 0
    new_claims: int = 0
    contradictions: int = 0
    pages_written: int = 0
    # Part E: how many nodes the plan called NEW were silently merged into a node a
    # sibling/concurrent writer created first (the Part-B commit-time re-resolve). Surfaced so the
    # success view is honest about the dedup ("N merged into existing"), not just a raw new count.
    merged_from_siblings: int = 0


class IngestResult(BaseModel):
    source_id: uuid.UUID
    digest: IngestDigest
    committed: bool
    write_plan: WritePlan | None = None
    touched_node_ids: list[str] = Field(default_factory=list)
