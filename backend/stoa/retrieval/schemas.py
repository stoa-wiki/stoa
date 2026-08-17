from __future__ import annotations

from pydantic import BaseModel, Field


class SeedHit(BaseModel):
    kind: str                 # "chunk" | "node" | "page"
    ref_id: str               # uuid as str
    brain_id: str
    text: str
    score: float              # cosine distance for vector hits (lower=closer); ts_rank_cd for lexical (higher=better); never compared cross-arm
    source_title: str = ""    # provenance label
    node_id: str | None = None  # for chunk/node hits that map to a graph node


class GraphContextNode(BaseModel):
    node_id: str
    brain_id: str
    name: str
    type: str = "entity"
    summary: str = ""
    relations: list[str] = Field(default_factory=list)   # e.g. "works_at -> Acme"
    claims: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)  # provenance of this node's active claims/edges (eval/debug)


class Citation(BaseModel):
    n: int                    # 1-based citation number
    source_title: str
    brain_name: str = ""      # display label (Brain.name is NOT unique — for reading, may collide)
    brain_id: str = ""        # stable unique key (brain UUID as str) — for unambiguous attribution
    ref: str = ""             # e.g. "chunk:<uuid>" / "node:<uuid>"


class ContextBlock(BaseModel):
    text: str
    citations: list[Citation] = Field(default_factory=list)


class RetrievalStage(BaseModel):
    """One step of the retrieval pipeline, for transparency (eval + UI). `ran` says whether the
    stage executed; `detail` carries a short human label (e.g. the reranker mode, or why it skipped).
    `candidates`/`selected` are the optional funnel counts (how many went IN vs. how many the stage
    kept) — populated on the retrieval stages so the trace tells the quantitative "N in → M kept"
    story; both None when a path doesn't record them (byte-identical to before when absent)."""
    name: str               # "vector" | "lexical" | "fuse" | "rerank" | "graph_walk" | "assemble"
    ran: bool
    detail: str = ""
    candidates: int | None = None   # how many entered this stage (None = not recorded)
    selected: int | None = None     # how many survived it (None = not recorded)


class SeedChunk(BaseModel):
    """A retrieved seed chunk: the chunk's clean text + the source it came from, ranked best-first.
    Originally passage-level-eval only; it is also surfaced (visibility-scoped) in the
    caller-facing "how stoa found this" trace so the UI shows the ACTUAL retrieved content, not just
    stage labels. `brain_id`/`brain_name` attribute each chunk to its brain for multi-brain queries
    (both "" on the eval path, which doesn't need them). `score` is the relevance score the pipeline
    assigned this chunk (reranker score when reranked, else the fused arm score); None when unknown,
    so the eval path (which doesn't carry it) is unchanged."""
    source_title: str
    text: str
    brain_id: str = ""
    brain_name: str = ""
    score: float | None = None   # relevance score for this passage (None = not carried)


class TraceConcept(BaseModel):
    """A knowledge-graph node the retrieval walk traversed, surfaced in the caller-facing trace so
    the UI can show WHICH concepts stoa followed. `brain_id`/`brain_name` attribute it to
    its brain for multi-brain queries."""
    name: str
    type: str = "entity"
    brain_id: str = ""
    brain_name: str = ""


class RetrievalTrace(BaseModel):
    """Eval/debug handle populated by retrieve(); ignored by chat/stream/CLI. Lets the eval
    harness measure seed-stage recall and post-walk context recall separately.
    All ids are Source uuids as strings."""
    seed_source_ids: list[str] = Field(default_factory=list)     # ranked best-first, deduped by source
    context_source_ids: list[str] = Field(default_factory=list)  # sources reached by seed+graph walk (PRE-budget recall potential, not what survived assembly truncation)
    # the graph NODES seeded into the PPR walk (stringified UUIDs), from nodes_for_chunks — the
    # node-seeding direct handle: it lets the eval harness measure whether a query's gold synonym-referenced node
    # was actually seeded (node_seed_recall), a signal the source-level metric can mask. Additive +
    # default-empty → no existing consumer is affected (the caller-facing view never exposes it).
    seed_node_ids: list[str] = Field(default_factory=list)
    graph_depth: int = 0                                         # the depth the walk actually used (for the on/off A/B)
    stages: list[RetrievalStage] = Field(default_factory=list)  # ordered, one per retrieval stage
    # the ranked seed chunk texts (best-first, deduped), so the eval harness can substring-match
    # passage-level gold quotes into what was actually retrieved. They also feed the caller-facing
    # trace view (visibility-scoped) so the "how stoa found this" UI shows the ACTUAL retrieved text.
    seed_chunk_texts: list[SeedChunk] = Field(default_factory=list)
    # The knowledge-graph nodes the walk actually traversed (best-first), so the trace view
    # can name the concepts stoa followed — not just say "walked the graph".
    concepts: list[TraceConcept] = Field(default_factory=list)
    # the models actually used, keyed by role (embed | rerank | chat), so the trace can name WHICH
    # models derived the answer. None = not populated (eval/debug path doesn't carry it); a role is
    # omitted from the map when it didn't run (e.g. no "rerank" key when no reranker was configured).
    models: dict[str, str] | None = None


class AnswerSource(BaseModel):
    """A source that backs the answer, keyed by Source (not by chunk) — the structured
    `sources[]` entry. `n` lists the citation number(s) this source supports (a source cited by
    two passages carries both). `stoa_url` is a resolvable, SERVER-CONSTRUCTED deep-link
    (`build_source_url`) that opens the exact source back in stoa; it is "" when the link could not
    be safely built (the citation is still returned — never blocked on the link). The `stoa_url`
    is a DISTINCT structured field, never interpolated into the sanitized `answer` prose, and never
    passed through `sanitize_text` (which would mangle a real URL). The free-text label fields
    (source_title/brain_name) ARE sanitized when returned on the MCP surface (ingested content)."""
    n: list[int] = Field(default_factory=list)   # citation number(s) this source backs (1-based)
    source_id: str = ""
    source_title: str = ""
    brain_id: str = ""                            # stable key (brain UUID as str)
    brain_name: str = ""                          # display label (may collide)
    stoa_url: str = ""                            # resolvable internal deep-link; "" if unbuildable


class RetrievalTraceView(BaseModel):
    """The SAFE, caller-facing subset of RetrievalTrace exposed on the ask response. Ordered stages
    + the source ids the seed/graph walk touched + the depth used, PLUS the
    ACTUAL retrieved content: the ranked seed chunk texts (`seed_chunks`) and the traversed graph
    concepts (`concepts`), each attributed to its brain for multi-brain queries.

    VISIBILITY BOUNDARY: every id/chunk/concept here came from the SAME retrieval that
    produced the answer, which `authorize_brain`/`_brain_ids` already scoped to the caller's own
    authorized brains — so the trace can only ever show content the caller was authorized to
    retrieve. It can NEVER carry another tenant's chunk text or concept (proven in
    test_provenance_cross_tenant). Populated only when the request set include_trace=True."""
    stages: list[RetrievalStage] = Field(default_factory=list)
    seed_source_ids: list[str] = Field(default_factory=list)
    context_source_ids: list[str] = Field(default_factory=list)
    graph_depth: int = 0
    # The ACTUAL retrieved content (visibility-scoped), so the UI shows real chunks +
    # concepts, not just stage labels.
    seed_chunks: list[SeedChunk] = Field(default_factory=list)
    concepts: list[TraceConcept] = Field(default_factory=list)
    # the models that derived the answer (embed | rerank | chat); None when not populated (a role is
    # omitted when it didn't run). Server-owned config strings, not ingested content.
    models: dict[str, str] | None = None


class RetrievedContext(BaseModel):
    seeds: list[SeedHit] = Field(default_factory=list)
    graph_nodes: list[GraphContextNode] = Field(default_factory=list)


class Retrieval(BaseModel):
    """Everything generation needs from the read-only retrieval phase: the assembled prompt,
    the context block, and the citations (derived from context — known before any token)."""
    prompt: str
    context: ContextBlock
    citations: list[Citation] = Field(default_factory=list)
    embedder_note: str = ""   # mixed-embedder warning/recommendation; empty when embedders uniform
    retrieval_note: str = ""   # active-mode / fail-open transparency (e.g. "semantic-only: lexical unavailable"); a later iteration reuses for reranker mode
    sources: list[AnswerSource] = Field(default_factory=list)  # Source-keyed provenance (deep-links)
    trace: RetrievalTrace | None = None   # eval/debug only; None on the hot chat path unless requested


class ChatAnswer(BaseModel):
    text: str
    citations: list[Citation] = Field(default_factory=list)
    retrieval_note: str = ""   # active-mode / fail-open transparency (mirrors Retrieval.retrieval_note)
    embedder_note: str = ""
    # Source-keyed provenance with resolvable deep-links (server-built, IDs-only).
    sources: list[AnswerSource] = Field(default_factory=list)
    # the safe, caller-facing retrieval trace — populated only when the caller opted in
    # (include_trace) so the hot chat path stays cheap. None = not requested / not built (fail-open).
    trace: RetrievalTraceView | None = None
    # an optional, confident-only gap-note (conflicting/stale/thin coverage). "" = no note.
    gap_note: str = ""
