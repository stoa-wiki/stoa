from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class BrainCreate(BaseModel):
    name: str
    description: str = ""


class SharedByOut(BaseModel):
    """The OWNER of a brain that's been shared TO the caller — surfaced on BrainOut so the dashboard
    can label a "shared with you" brain with who shared it. `name` is the display label
    (display_name → email → short-uuid). This mirrors the get_grants convention (auth.py), NOT the
    added_by attribution: added_by deliberately never exposes email, but here — as with get_grants —
    the owner who shared the brain is legitimately visible to the grantee (symmetric)."""
    id: str
    name: str


class BrainOut(BaseModel):
    id: str
    name: str
    description: str = ""
    embed_model_id: str = ""
    embed_dim: int | None = None
    auto_write: bool = False
    # Maintenance (lint/prune) sharing posture. False (default) = OWNER-ONLY maintenance; True = a
    # WRITE-grantee may also run it (owner opt-in). Additive + defaults false → single-user
    # byte-identical (mirrors auto_write). Set via the owner-only /curation-shared endpoint.
    curation_shared: bool = False
    # Per-stage model-editing sharing posture. False (default) = OWNER-ONLY model editing; True = a
    # WRITE-grantee may also change per-stage models (owner opt-in). Additive + defaults false → single-user
    # byte-identical (mirrors curation_shared). Set via the owner-only /models-shared endpoint.
    models_shared: bool = False
    # Additive owned-vs-shared signal for the brain list: `shared` is True when the caller is a real
    # identity and this brain is owned by SOMEONE ELSE (reached via a BrainGrant), with `shared_by`
    # then carrying the owner's {id, name}. In none-mode / for a caller's own brain both stay
    # inert (False / None) — single-user UX is byte-identical. Only the list endpoint populates them.
    shared: bool = False
    shared_by: SharedByOut | None = None


class AutoWriteUpdate(BaseModel):
    enabled: bool


class AutoWriteOut(BaseModel):
    auto_write: bool


class CurationSharedUpdate(BaseModel):
    enabled: bool


class CurationSharedOut(BaseModel):
    curation_shared: bool


class ModelsSharedUpdate(BaseModel):
    enabled: bool


class ModelsSharedOut(BaseModel):
    models_shared: bool


# --- Layer-1: conversation threads (the threads-history sidebar) ---
class ConversationCreate(BaseModel):
    """POST body for creating a thread. `title` is optional — an empty title is the default (the app
    renames a thread later, or derives one from the first turn). The body itself is optional on the
    request (a bare POST creates an empty thread)."""
    title: str = ""


class ConversationOut(BaseModel):
    """One thread in the sidebar. Snake_case field-for-field like the other *Out schemas. `updated_at`
    drives the newest-first sort (bumped on every persisted turn)."""
    id: str
    title: str = ""
    updated_at: datetime | None = None


class MessageOut(BaseModel):
    """One turn in a thread's transcript. role = "user" | "assistant"."""
    role: str
    text: str
    created_at: datetime | None = None
    # reopened-provenance: the ASSISTANT turn's deep-linkable sources (the SAME grain as
    # AnswerOut.sources / the streaming `done` payload), so a reopened thread renders clickable [n] +
    # a Sources block. None for user turns AND legacy rows (pre-0029) — those render as plain prose.
    # Pydantic coerces the stored JSONB dicts into SourceOutProvenance (they share field names).
    sources: list[SourceOutProvenance] | None = None


class ConversationMessagesOut(BaseModel):
    """A thread's transcript: the conversation header + its messages, oldest-first."""
    conversation: ConversationOut
    messages: list[MessageOut] = Field(default_factory=list)


class SourceOut(BaseModel):
    id: str
    title: str
    status: str


class IngestOut(BaseModel):
    source_id: str
    committed: bool
    new_entities: int
    updated_entities: int
    new_claims: int
    contradictions: int
    pages_written: int
    # Nodes the plan called new that the commit-time re-resolve silently merged into a
    # node a sibling/concurrent writer created first. Defaulted so older job payloads still parse.
    merged_from_siblings: int = 0


class IngestJobAccepted(BaseModel):
    """Returned (HTTP 202) when an ingest/commit/reanalyze job is dispatched to the
    background. The client polls GET /ingest-jobs/{job_id} for progress + final result."""
    job_id: str


class IngestBatchAccepted(BaseModel):
    """Returned (HTTP 202) when a batch of 1..N files is dispatched. One job id per file, in
    upload order. The client polls each / watches the activity panel."""
    job_ids: list[str]


class IngestJobOut(BaseModel):
    job_id: str
    kind: str                              # analyze | commit | reanalyze
    status: str                            # pending | running | retrying | done | error
    stage: str = ""                        # canonical stage id (see ingest.stages)
    step_i: int = 0
    step_n: int = 0                        # 0 = no sub-count for this stage
    detail: str = ""
    source_id: str | None = None
    result: IngestOut | None = None        # populated when status == "done"
    error_detail: str | None = None        # populated when status == "error"
    is_retryable: bool = False             # true when the user can manually retry (status == "error")
    title: str = ""                        # human filename for display (from job_input["filename"])
    review: bool = False                   # analyze job dispatched in review mode (job_input["mode"])


class AwaitingReviewOut(BaseModel):
    """A source staged for review (status == 'review') that the user hasn't approved/discarded
    yet — surfaced so a review left mid-flow isn't orphaned."""
    source_id: str
    title: str
    created_at: str = ""


# --- review (staged plan) detail ---
class CandidateOut(BaseModel):
    """An existing node offered as a possible merge target for a new entity, with a 0–100
    confidence (derived from cosine distance) for display in the resolve step."""
    node_id: str
    name: str
    summary: str = ""
    confidence: int


class StagedEntityOut(BaseModel):
    name: str
    type: str = "entity"
    summary: str = ""
    is_new: bool = True
    claims: list[str] = Field(default_factory=list)        # claim texts about this entity
    relationships: list[str] = Field(default_factory=list)  # e.g. "works_at -> Acme"
    # vector-similarity merge candidates (review only); suggested = top candidate is within
    # the auto-accept threshold and arrives pre-selected as "will merge" (reversible).
    candidates: list[CandidateOut] = Field(default_factory=list)
    suggested: bool = False


class StagedPlanOut(BaseModel):
    source_id: str
    description: str = ""
    # inferred document genre (transcript|email|spec|...|other), surfaced READ-ONLY as a
    # transparency signal in the review card. "" when nothing was inferred.
    genre: str = ""
    new_entities: int
    updated_entities: int
    total_claims: int
    contradictions: int
    # new entities arriving pre-selected to merge into an existing node (within auto-accept).
    # The summary card surfaces this; the live count in the UI reflects the slider.
    merges_suggested: int = 0
    # entities grouped by type → list of entities (each with its nested claims/rels)
    groups: dict[str, list[StagedEntityOut]] = Field(default_factory=dict)


class CommitRequest(BaseModel):
    exclude_entities: list[str] = Field(default_factory=list)  # entity names to drop
    exclude_claims: list[str] = Field(default_factory=list)    # claim texts to drop
    # confirmed fuzzy merges: extracted entity display-name → existing target node id
    merges: dict[str, str] = Field(default_factory=dict)
    # edited description from the review step; None leaves the staged/auto value intact,
    # "" clears it. The UI must send None (omit the field) for "unchanged", not "".
    description: str | None = None


class ReanalyzeRequest(BaseModel):
    instructions: str


class ReembedRequest(BaseModel):
    embed_model_id: str


class AskRequest(BaseModel):
    question: str
    also_brain_ids: list[str] = Field(default_factory=list)
    file_back: bool = False
    title: str = ""
    # Optional per-request chat model (a litellm provider/model string from a configured provider).
    # Applied as a one-call CHAT override; None/empty = the brain's configured chat model.
    model: str | None = None
    # Opt into the structured retrieval trace ("how stoa found this"). Off by default so the
    # hot chat path stays cheap; the frontend sets it when opening the trace drawer.
    include_trace: bool = False
    # Layer-1: optional per-chat thread. When set (and valid + owned + pinned to this brain), the
    # conversation's bounded working-context FRAMES the question (reference resolution) and this turn is
    # persisted as durable Message rows + the scratchpad is regenerated. None (the default) = today's
    # single-turn path, BYTE-IDENTICAL: no context load, no message writes. GROUNDING FIREWALL: the
    # conversation state frames the QUESTION only — a cited answer still comes ONLY from the brain.
    conversation_id: str | None = None


class CitationOut(BaseModel):
    n: int
    source_title: str = ""
    brain_name: str = ""   # display label (may collide — Brain.name isn't unique)
    brain_id: str = ""     # stable unique key (brain UUID as str) for unambiguous attribution
    ref: str = ""


class SourceOutProvenance(BaseModel):
    """A Source backing the answer, with a resolvable `stoa_url` deep-link the frontend renders
    as a "view in stoa" hotlink. `stoa_url` is SERVER-CONSTRUCTED from trusted internal ids only
    (never document/LLM content) and validated at the assert_internal_https_url boundary; "" when a
    link couldn't be safely built (the source is still returned). Distinct from `SourceOut` (the
    ingest source list) — this is the ask-response provenance grain."""
    n: list[int] = Field(default_factory=list)   # citation number(s) this source backs (1-based)
    source_id: str = ""
    source_title: str = ""
    brain_name: str = ""
    brain_id: str = ""
    stoa_url: str = ""


class TraceStageOut(BaseModel):
    name: str
    ran: bool
    detail: str = ""
    # Funnel: how many entered this stage vs. how many it kept ("N candidates → M kept"); both
    # None when a path doesn't record them (absent on the eval/debug path, unchanged when omitted).
    candidates: int | None = None
    selected: int | None = None


class TraceChunkOut(BaseModel):
    """One retrieved seed chunk in the caller-facing trace: the actual clean text stoa
    read + its source, brain-attributed for multi-brain queries. Visibility-scoped."""
    source_title: str = ""
    text: str = ""
    brain_id: str = ""
    brain_name: str = ""
    # The relevance score the pipeline assigned this passage; None when not carried.
    score: float | None = None


class TraceConceptOut(BaseModel):
    """One knowledge-graph concept the walk traversed, brain-attributed."""
    name: str
    type: str = "entity"
    brain_id: str = ""
    brain_name: str = ""


class RetrievalTraceOut(BaseModel):
    """The safe, caller-facing retrieval trace — ordered stages + the
    source ids the walk touched + the depth used, PLUS the ACTUAL retrieved content (the ranked
    seed `chunks` + the traversed `concepts`, each brain-attributed). Visibility-scoped: every id/
    chunk/concept came from the caller's own already-brain-scoped retrieval, so it can never expose
    another tenant's content. Present only when the request set include_trace=True."""
    stages: list[TraceStageOut] = Field(default_factory=list)
    seed_source_ids: list[str] = Field(default_factory=list)
    context_source_ids: list[str] = Field(default_factory=list)
    graph_depth: int = 0
    chunks: list[TraceChunkOut] = Field(default_factory=list)
    concepts: list[TraceConceptOut] = Field(default_factory=list)
    # The models that derived the answer (embed | rerank | chat); None when not populated. A role
    # is omitted when it didn't run. Server-owned config strings, not ingested content.
    models: dict[str, str] | None = None


class AnswerOut(BaseModel):
    text: str
    citations: list[CitationOut] = Field(default_factory=list)
    embedder_note: str = ""   # mixed-embedder warning/recommendation; empty when embedders uniform
    retrieval_note: str = ""   # active retrieval mode / fail-open transparency (e.g. "hybrid + reranked (local)")
    # Source-keyed provenance with resolvable deep-links (server-built, IDs-only).
    sources: list[SourceOutProvenance] = Field(default_factory=list)
    # A confident-only gap-note (stale/thin/conflicting coverage); "" when nothing to flag.
    gap_note: str = ""
    # The retrieval trace — populated only when the request opted in (include_trace).
    trace: RetrievalTraceOut | None = None


class LibraryHitOut(BaseModel):
    """One type-delineated Library search result. `type` is page|concept|source; `ref` is the
    item's stable handle (page path, or Node/Source uuid as str) the frontend uses to open it."""
    type: str
    ref: str
    title: str
    brain_id: str
    subtitle: str = ""
    favorite: bool = False   # whether the caller has this item starred (fills the search star state)


class LibrarySearchOut(BaseModel):
    query: str
    results: list[LibraryHitOut] = Field(default_factory=list)


class FavoriteToggleRequest(BaseModel):
    item_type: str          # page | concept | source
    item_ref: str           # page path, or Node/Source uuid as str


class FavoriteOut(BaseModel):
    item_type: str
    item_ref: str
    brain_id: str
    favorite: bool          # the new state after the toggle (True = now starred)


class FavoriteItemOut(BaseModel):
    """A stored favorite in the caller's shelf. `title`/`subtitle` are resolved best-effort from the
    live item (a since-deleted item still lists with its ref as the title — never a broken row)."""
    item_type: str
    item_ref: str
    brain_id: str
    title: str = ""
    subtitle: str = ""


class PageSummaryOut(BaseModel):
    path: str
    kind: str
    title: str
    updated_at: str = ""


class PageLinkOut(BaseModel):
    target_path: str
    resolved: bool = False


class PageBacklinkOut(BaseModel):
    path: str
    title: str


class PageDetailOut(BaseModel):
    path: str
    kind: str
    title: str
    body: str
    updated_at: str = ""
    links: list[PageLinkOut] = Field(default_factory=list)
    backlinks: list[PageBacklinkOut] = Field(default_factory=list)


class LogEntryOut(BaseModel):
    ts: str
    kind: str
    summary: str = ""


class SourcePassageOut(BaseModel):
    """One chunk of a source, ordinal-keyed so the #passage-{ordinal} fragment in a stoa_url
    deep-link can scroll/highlight the exact passage the citation points at."""
    ordinal: int
    text: str


class SourceDetailOut(BaseModel):
    """Deep-link target: a source's metadata + its passages (chunks), so the SPA can open the
    exact source a `stoa_url` points at. Read-only, visibility-scoped. `passages` is the denoised
    text stoa extracted (the same text the graph is built from); the raw upload stays untouched."""
    id: str
    brain_id: str
    title: str
    description: str = ""
    content_type: str = ""
    status: str = ""
    passages: list[SourcePassageOut] = Field(default_factory=list)


class SourceContentOut(BaseModel):
    """Source reader body for the Denoised/Raw toggle. `variant` is what was asked for
    ("denoised" | "raw"); `format` is "markdown" | "text". `text` is the full document text (capped
    at ~200KB → `truncated`). `is_binary` marks a raw original that isn't UTF-8 text (a PDF/image →
    `text` is empty + `note` explains). `note` carries any honest degradation (fell back to converted/
    passages/description, binary original, or truncation) — empty when the exact variant was served."""
    source_id: str
    variant: str            # "denoised" | "raw"
    format: str             # "markdown" | "text"
    text: str
    truncated: bool = False
    is_binary: bool = False
    note: str | None = None


# --- sources catalog ---
class AddedByOut(BaseModel):
    id: str
    name: str


class SourceSummaryOut(BaseModel):
    """One committed source in the Sources browser / tree / 'Recently added' list. `category` is
    a friendly label derived from the inferred genre (content_type) — no DB column. `added_by` is the
    uploader identity ({id,name}) or null (none-mode/solo/pre-existing sources have no uploader)."""
    id: str
    title: str
    category: str
    content_type: str
    added_at: datetime | None
    concept_count: int
    claim_count: int
    snippet: str
    added_by: AddedByOut | None


# --- concepts listing ---
class ConceptOut(BaseModel):
    """One card in the concepts gallery: the extracted node plus its two derived signals
    (degree = incident edges, claim_count = active claims). `id` is the node uuid — the detail
    view is served by the existing entity lookup (MCP stoa_entity / wiki entities/<slug>.md)."""
    id: str
    name: str
    type: str = "entity"
    aliases: list[str] = Field(default_factory=list)
    summary: str = ""
    degree: int = 0
    claim_count: int = 0


class ConceptsPageOut(BaseModel):
    """A paged slice of a brain's concepts. `total` = count of the FILTERED set (for paging);
    `types` = the brain's full distinct type set (filter chips, independent of the current page)."""
    concepts: list[ConceptOut] = Field(default_factory=list)
    total: int = 0
    types: list[str] = Field(default_factory=list)


# --- interactive graph ---
class GraphNodeOut(BaseModel):
    id: str            # node uuid (click → concept detail / wiki page)
    label: str         # display name
    type: str = "entity"  # entity type → the --type-* palette


class GraphEdgeOut(BaseModel):
    id: str            # edge uuid (stable client key)
    source: str        # src node uuid
    target: str        # dst node uuid
    relation: str = "" # relation label; direction is source→target


class GraphOut(BaseModel):
    """Viz-ready, adaptively-bounded graph snapshot. `mode`: "full" (small brain → whole graph),
    "seeded" (large brain → top-N-by-degree core), or "focus" (ego-subgraph around ?focus).
    `total_nodes` = the brain's true node count; `truncated` = nodes and/or edges were capped
    (the client shows "expand" affordances). `focus` echoes the focus node id when set."""
    nodes: list[GraphNodeOut] = Field(default_factory=list)
    edges: list[GraphEdgeOut] = Field(default_factory=list)
    mode: str = "full"
    total_nodes: int = 0
    truncated: bool = False
    focus: str | None = None


# --- concept detail (facts card) + history timeline ---
class KeyClaimOut(BaseModel):
    """One active, cited fact on the concept's facts card. `source_title` is resolved from the
    source_id (null for a source-less/user-authored claim); `passage` is reserved for a future
    supporting-quote surface (unset today).

    Verbatim provenance surfaced on the facts card:
      * `source_quote` — the exact substring the claim was extracted from (null for a legacy/
        source-less claim, or one whose quote couldn't be located).
      * `source_verified` — the faithfulness verdict: True when the quote was located (or for legacy
        claims that predate the gate, whose stored verdict is NULL → treated as verified); False ONLY
        when the quote could NOT be located (a likely fabrication → surfaced calmly, never dropped).
      * `passage_ordinal` — the ordinal of the source chunk the quote lives in, driving the
        `#passage-{ordinal}` deep-link back to the exact passage. Null when the claim has no located
        chunk (legacy/unverified/imported).

    Bitemporal-lite valid-time surfaced on the facts card:
      * `valid_from` / `valid_to` — the real-world interval the claim is true, exactly as the source
        stated it (never inferred). `valid_to` null = open/ongoing ("since …"). Both null for the vast
        majority (no explicit date) + all legacy/imported claims → the frontend renders no interval.
      * `valid_precision` — the stated granularity (year|month|day|datetime) the frontend formats the
        endpoints at ("2019" / "Jun 2020"). It is display-formatting metadata, NOT shown as jargon."""
    id: str
    text: str
    source_id: str | None = None
    source_title: str | None = None
    passage: str | None = None
    source_quote: str | None = None
    source_verified: bool = True
    passage_ordinal: int | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    valid_precision: str | None = None


class RelatedNodeOut(BaseModel):
    """A labeled relationship to another concept — used for both outgoing (`related`) and incoming
    (`backlinks`) edges. `relation` is the edge's directional label (source→target)."""
    id: str
    name: str
    type: str
    relation: str


class BuiltFromOut(BaseModel):
    """A source this concept's facts were extracted from (the provenance list)."""
    source_id: str
    title: str
    content_type: str


class ConceptDetailOut(BaseModel):
    """Structured facts for a concept: active cited claims, outgoing relations (labeled),
    backlinks (incoming, labeled), the built-from sources, and `page_path` — the wiki entity
    page (entities/<slug>.md) that carries the prose. Brain-scoped; no cross-tenant leak."""
    id: str
    name: str
    type: str
    aliases: list[str]
    summary: str
    key_claims: list[KeyClaimOut]
    related: list[RelatedNodeOut]
    backlinks: list[RelatedNodeOut]
    built_from: list[BuiltFromOut]
    page_path: str


class HistoryEventOut(BaseModel):
    """One event on a concept's fact-history timeline. `kind` is "add" (a claim/relation was
    added) or "supersede" (a claim was retired). `added_by` is the uploader identity ({id,name})
    or null. `superseded_by_text` (supersede events only) is the text of the claim that REPLACED the
    retired one — the Claim.superseded_by link surfaced so the timeline can show what came next; null
    for 'add' events and for legacy supersedes with no link (renders as before). Additive + back-compat.
    Endpoint returns newest-first; the underlying producer is ascending."""
    kind: str
    text: str
    at: datetime | None
    source_id: str | None = None
    source_title: str | None = None
    added_by: AddedByOut | None = None
    superseded_by_text: str | None = None


class ExportOut(BaseModel):
    nodes: int
    edges: int
    claims: int
    sources: int
    pages: int
    events: int
    entity_pages_written: int


class ImportOut(BaseModel):
    nodes: int
    edges: int
    claims: int
    sources: int
    pages: int
    events: int
    embeddings: int
    warning: str = ""
    # B₁: the server-side re-verification verdict for the imported brain's tamper-evident Event
    # chain, surfaced on the real /rebuild client path. True IFF the transferred chain recomputes intact
    # (recomputed server-side; client-supplied hashes are never trusted). history_broken_seq points at
    # the first broken link when False; history_detail is a plain-language reason.
    history_verified: bool = True
    history_detail: str = ""
    history_broken_seq: int | None = None


class ApprovedFinding(BaseModel):
    """One human-approved finding key for a per-finding prune. Keyed on the (kind, target_id) TUPLE,
    not target_id alone: target_id is a uuid string and unique per finding in practice, but a node
    could theoretically surface under two kinds (e.g. exact-name AND vector duplicate_node), so the
    pair is the safe, unambiguous approval key."""
    kind: str
    target_id: str


class MaintenanceRequest(BaseModel):
    kind: str                       # "lint" | "prune"
    # prune go/no-go: the SET of findings a human explicitly approved to apply, keyed on
    # (kind, target_id). Only the actionable kinds (contradiction/orphan_page/duplicate_node) are
    # ever applied; report-only kinds (stale_claim/dangling_link) map to action "none" and are never
    # applied even if listed here. lint ignores this.
    approved: list[ApprovedFinding] = Field(default_factory=list)
    # Back-compat "select all" affordance: apply EVERY actionable finding (non-interactive). Defaults
    # false so the safe per-finding path is the default — a prune with neither `approved` nor
    # `apply_all` applies nothing. lint ignores it.
    apply_all: bool = False


class FindingOut(BaseModel):
    kind: str
    target_id: str
    detail: str = ""
    # E7 preview fields — additive + back-compat (all default so an old client ignores them).
    # related_id is the survivor node (merge) / older claim (supersede); it was previously DROPPED
    # by the route, so the UI couldn't show which node survives. subject/related_label are clean,
    # jargon-free human strings the UI renders a plain-English before→after from (e.g. the dup name
    # merging into the survivor name; the newer claim kept vs the older one superseded; the page path).
    related_id: str | None = None
    subject: str = ""
    related_label: str = ""


class PruneOutcome(BaseModel):
    """Per-item result of a prune (E7): what happened to ONE finding + why, so the UI shows a
    per-finding outcome instead of a bare "applied N, skipped M"."""
    kind: str
    target_id: str
    applied: bool
    reason: str  # applied | report-only | not approved | no change needed
    subject: str = ""
    related_label: str = ""


class BrainHealthStats(BaseModel):
    """Cheap brain-scoped composition counts for the Health tab's "worth knowing" read — computed in
    the route as a handful of COUNT(*)s on a lint the user already initiated. Lets the header say
    "117 entities · 200 facts · 43 pages" and frame the report-only empty-entity count against a
    positive denominator ("35 of 117 entities are still just names"). Additive + back-compat: only
    lint populates it; an old client ignores it. `facts` counts ACTIVE claims (superseded history is
    kept but is not a live fact)."""
    entities: int = 0     # Node rows in the brain
    facts: int = 0        # active claims
    pages: int = 0
    sources: int = 0


class MaintenanceOut(BaseModel):
    kind: str
    findings: list[FindingOut] = Field(default_factory=list)
    applied: int = 0
    skipped: int = 0
    # E7: per-item apply results (empty for lint / when nothing was proposed). Additive.
    outcomes: list[PruneOutcome] = Field(default_factory=list)
    # Brain composition counts, populated for lint only (None for prune / old clients). Additive.
    stats: BrainHealthStats | None = None


class MaintenanceJobOut(BaseModel):
    """One recent maintenance run, for the E7 "recent activity" strip. Reads a MaintenanceJob row
    (owner/curation-gated identically to POST /maintenance)."""
    id: str
    kind: str                       # lint | prune
    mode: str                       # auto | interactive
    status: str
    applied_changes: dict = Field(default_factory=dict)
    created_at: datetime
    # How many findings this run recorded (from the stored findings JSON) — lets the header show a
    # plain trend ("down from 28 last check"). Additive; defaults 0 for an old client / empty row.
    findings_count: int = 0


class CurateActivityOut(BaseModel):
    """One knowledge-decision (curation) record in the Health tab's curate-activity feed — the WHO /
    WHEN / WHY of a supersede / merge / delete. Reads a brain-scoped Event(kind="curate") row.

    `actor` is {id, name} or null. The label is resolved display_name → email → short-uuid — the SAME
    convention as SharedByOut, NOT the privacy-limited added_by 'member' fallback: this read is
    owner/curation-gated (require_curation), so the acting identity is legitimately visible to the
    viewer (symmetric, like the owner surfaced by SharedByOut). NULL actor = none-mode (no real actor)
    or a legacy row → the frontend renders "you" (none-mode) / "unattributed" (legacy)."""
    actor: AddedByOut | None = None
    summary: str = ""
    at: datetime


class HistoryIntegrityOut(BaseModel):
    """The Health tab's tamper-evident 'history verified ✓' signal (B₁). Reports whether a brain's
    per-brain SHA-256 hash-chain over its Event log recomputes intact.

    `ok` True = nothing in the sealed history was altered or removed since it was recorded (including
    after the brain was shared or exported). `ok` False = the chain broke; `broken_seq` names the first
    offending sequence and `reason` classifies it (entry_hash_mismatch = a field was edited;
    sequence_gap = an event was deleted; duplicate_seq / broken_link = reordered or inserted). `legacy_count`
    counts pre-seal rows (from a brain upgraded before the seal existed) — never a break. Owner/curation-
    gated (require_curation), same as the curate-activity feed it sits beside."""
    ok: bool
    verified_count: int = 0
    legacy_count: int = 0
    total: int = 0
    broken_seq: int | None = None
    reason: str = ""


class SettingsUpdate(BaseModel):
    llm_provider: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    google_api_key: str | None = None
    bedrock_api_key: str | None = None
    ollama_base_url: str | None = None
    aws_region: str | None = None
    model_describe: str | None = None
    model_extract: str | None = None
    model_reconcile: str | None = None
    model_chat: str | None = None
    model_embed: str | None = None
    model_reranker: str | None = None


class ValidateProviderRequest(BaseModel):
    provider: str
    model: str
    mode: str = "chat"  # "chat" | "embedding"
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    google_api_key: str | None = None
    bedrock_api_key: str | None = None
    ollama_base_url: str | None = None
    aws_region: str | None = None


class ValidateProviderResult(BaseModel):
    ok: bool
    message: str
    # Live models discovered during the probe (Ollama GET /api/tags). None for providers we don't
    # enumerate (openai/anthropic/bedrock) — backward-compatible with existing clients.
    models: list[str] | None = None


class BrainModelsUpdate(BaseModel):
    overrides: dict[str, str]  # {task: "provider/model"}; empty value clears that task
