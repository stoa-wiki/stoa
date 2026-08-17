"""Partition seam — location-agnostic retrieval, wired into the pipeline.

Retrieval before this seam ran as ONE session over all authorized `brain_ids`. A multi-tenant
deployment (and the federated local+cloud case) needs retrieval split into per-owner PARTITIONS: each
partition retrieves for *its* brains on *its own credentials* and returns a SELF-CONTAINED, enriched
contribution; a coordinator only FUSES the contributions and synthesizes one answer.

`pipeline.retrieve(partitions=None)` (the OSS / self-host DEFAULT) builds ONE `LocalPartition` over
all brain_ids and fuses it — BYTE-IDENTICAL to the pre-seam single-session path (the full existing
retrieval suite passing unchanged is the proof). The single-contribution case hands its seeds to
assemble_context UNTRUNCATED (token-budget-only, like before), so no fusion-width truncation can
diverge from the old behavior; the rank-fusion width only applies when fusing ≥2 partitions.
`retrieve(partitions=[...])` fans out over explicit partitions (cross-tenant / federated), where
fusion is by rank (RRF) across partitions — see the mixed-embedder/cross-tenant note in retrieval.md.

Why self-contained + enriched (not bare `(id, score)`) — the locked design decision:
  * A cross-encoder reranker must re-read the raw `(query, passage)` text, so the partition must
    carry its passage TEXT (already on `SeedHit.text`) — the coordinator cannot re-fetch it from a
    remote partition's DB.
  * A remote partition has no shared session to hand a central graph walk, so each partition walks
    ITS OWN graph and returns the reached context — the coordinator only merges + assembles.
  * The coordinator fuses across partitions BY RANK (`rrf_merge`), never by raw score — scores are
    not comparable across partitions (different embedder spaces / a remote MCP partition returns
    ranks, not calibrated scores), exactly as the mixed-embedder path already fuses (`groups.py`).

LOCATION-AGNOSTIC: the `RetrievalPartition` protocol takes "a way to retrieve for this partition's
brains" and returns self-contained data (no live ORM rows cross the boundary). `LocalPartition`
reads a DB `Session`; a future `RemotePartition` calls MCP and returns the SAME
`RetrievalContribution` shape, so `fuse_contributions` works unchanged behind the identical seam.

Session-free coordinator: `fuse_contributions` builds `sources[]` + the trace from the CARRIED
provenance via the shared `provenance.build_sources_from_map` / `pipeline._build_trace_from_map`
cores (the same code the today-path uses after its own DB resolve) — so there is ONE implementation,
and a remote partition's JSON map builds the identical output with no session.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.config import Settings
from stoa.providers.llm import LLMProvider
from stoa.providers.models import Task
from stoa.retrieval.assemble import assemble_context
from stoa.retrieval.gate import GateDecision, retrieval_gate
from stoa.retrieval.graph import expand_graph, nodes_for_chunks
from stoa.retrieval.groups import group_brains_by_embedder, rrf_merge
# The retrieval INTERNALS live on the pipeline module — LocalPartition IS that logic, extracted.
# Reference the reranker BUILDER (build_reranker_for) THROUGH the pipeline module (not a direct
# providers.reranker import) so the established pipeline reranker patch-point stays the ONE reranker
# seam — exactly like the `_safe_vector`/`_safe_lexical` wrappers reference the pipeline module's
# `vector_search`/`lexical_search` globals. `build_reranker_for(model, settings, session)` is the reranker-builder
# seam: with NO builder installed it is byte-identical to the old `get_reranker(model, settings)`
# (session ignored); an installed managed builder reads the partition's armed session to return a
# tenant-stamping reranker. Existing rerank-pipeline tests monkeypatch `pipeline.build_reranker_for`.
from stoa.retrieval import pipeline as _pipeline
from stoa.retrieval.pipeline import (
    _build_trace_from_map,
    _primary_brain_reranker,
    _rerank_worthwhile,
    _safe_lexical,
    _safe_rerank,
    _safe_vector,
)
from stoa.retrieval.provenance import build_sources_from_map
from stoa.retrieval.schemas import (
    GraphContextNode,
    Retrieval,
    RetrievalStage,
    SeedHit,
)
from stoa.retrieval.synthesize import build_answer_prompt


def _unique_seed_count(ranked_lists: list[list[SeedHit]]) -> int:
    """How many DISTINCT seeds survive fusion (deduped by (kind, ref_id)) — the `selected` count for
    the fuse stage's funnel. Mirrors rrf_merge's dedupe key without materializing the merge."""
    seen: set[tuple[str, str]] = set()
    for lst in ranked_lists:
        for hit in lst:
            seen.add((hit.kind, hit.ref_id))
    return len(seen)


@dataclass
class RetrievalContribution:
    """One partition's SELF-CONTAINED, enriched contribution to a fused retrieval.

    Everything the coordinator needs to fuse + assemble WITHOUT touching the partition's session
    again — so a remote partition can return exactly this (as JSON) over MCP:

      * ``seeds``            — the partition's final ranked seeds (best-first), post gate/rerank/
                               graph-walk-promotion, each carrying its passage TEXT + provenance
                               label (so the coordinator, or a reranker, can re-read the passage).
      * ``graph_nodes``      — the partition's OWN graph context (PPR/fixed-hop walk output),
                               self-contained (names/summaries/relations/claims/source_ids).
      * ``source_by_chunk``  — resolved provenance for each chunk seed: ref_id -> (source_id,
                               ordinal). The partition resolves this locally; it lets the
                               coordinator build the Source-keyed `sources[]` + trace with NO
                               session and NO ORM rows crossing the boundary.
      * ``brain_names``      — brain_id(str) -> display name, for multi-brain attribution.
      * ``notes``            — this partition's fail-open / active-mode notes.
      * ``stages``           — this partition's ordered pipeline stage records (trace fragment).
      * ``embedder_note``    — the partition's own mixed-embedder note (a partition may itself hold
                               several brains on different embedders).
      * ``models``           — the models THIS partition used, keyed by role (embed | rerank): the
                               anchor embedder that searched by meaning, and the reranker (only when
                               one resolved). The coordinator merges these + adds the CHAT model
                               (which it owns) into the trace's `models` map.
    """

    seeds: list[SeedHit] = field(default_factory=list)
    graph_nodes: list[GraphContextNode] = field(default_factory=list)
    source_by_chunk: dict[str, tuple[str, int]] = field(default_factory=dict)
    brain_names: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    stages: list[RetrievalStage] = field(default_factory=list)
    embedder_note: str = ""
    models: dict[str, str] = field(default_factory=dict)
    # the graph nodes THIS partition seeded into its walk (stringified UUIDs, from nodes_for_chunks) —
    # carried so the coordinator can surface them on the trace's seed_node_ids for the node-seeding metric.
    seed_node_ids: list[str] = field(default_factory=list)


class RetrievalPartition(Protocol):
    """The location-agnostic seam. A partition knows how to retrieve for its own brains on its own
    credentials and returns a self-contained `RetrievalContribution`. `LocalPartition` reads a DB
    session; a future `RemotePartition` calls MCP — same method, same return shape.

    TWO CONTRACTS the coordinator does NOT enforce (the caller MUST honor them):
    1. **Session isolation (thread-safety).** When >1 partition is fanned out concurrently
       (`pipeline._run_partitions`), each partition MUST own its OWN DB `Session`/connection — a
       SQLAlchemy `Session` is NOT thread-safe, and two partitions sharing one on the fan-out threads
       corrupts the unit-of-work (verified). A `LocalPartition` per tenant/owner gets its own session
       (the whole point of per-owner partitions). NEVER share a `Session` across partitions.
    2. **Authorized membership.** `retrieve(partitions=[...])` trusts the partition set verbatim — it
       does NOT re-derive from `brain_ids`. The caller MUST build partitions ONLY from the authorized
       visible-set (the same set `chat.py` `_brain_ids`/`visible_brain_ids` produces), or admit an
       unauthorized brain (BOLA). In OSS this never bites (partitions is always None; the API path
       governs); the caller that builds explicit partitions owns this contract."""

    def retrieve(self, question: str, *, candidate_k: int | None = None) -> RetrievalContribution:
        ...


class LocalPartition:
    """A partition backed by a local DB `Session` (the OSS single-tenant reality, and the same-node
    multi-tenant case). Runs today's seed → gate → rerank → graph-walk logic SCOPED to `brain_ids`,
    i.e. the enrichment happens INSIDE the partition — which is what lets a remote partition drop in
    behind the same interface. This is the smallest faithful slice of `pipeline.retrieve` up to (but
    not including) the assemble/synthesize step, which is the coordinator's job.

    Session-ownership contract (see `RetrievalPartition`): when concurrently fanned out, each
    `LocalPartition` MUST be given its OWN `Session` — never a shared one (SQLAlchemy `Session` is not
    thread-safe). The OSS default path runs a single partition INLINE on the request session (no
    thread), so this only binds the multi-partition fan-out."""

    def __init__(self, session: Session, brain_ids: list[uuid.UUID], llm: LLMProvider,
                 settings: Settings, *, reranker_override: str | None = None):
        self._session = session
        self._brain_ids = brain_ids
        self._llm = llm
        self._settings = settings
        self._reranker_override = reranker_override

    def retrieve(self, question: str, *, candidate_k: int | None = None) -> RetrievalContribution:
        session, settings, llm, brain_ids = (
            self._session, self._settings, self._llm, self._brain_ids)
        grouping = group_brains_by_embedder(session, brain_ids)
        cand_k = candidate_k if candidate_k is not None else settings.retrieval_candidate_k
        cand_k = max(cand_k, settings.retrieval_seed_k)

        per_signal_seeds: list[list[SeedHit]] = []
        notes: list[str] = []
        vector_notes: list[str] = []
        vector_ran = False
        n_vector = 0
        for embed_model, group_brain_ids in grouping.groups:
            qvec = llm.for_embedder(
                None if embed_model == "(default)" else embed_model).embed(question)
            hits, note = _safe_vector(session, group_brain_ids, qvec, cand_k)
            per_signal_seeds.append(hits)
            n_vector += len(hits)
            if hits:
                vector_ran = True
            if note:
                notes.append(note)
                vector_notes.append(note)
        lexical_ran = False
        lexical_note = ""
        n_lexical = 0
        if settings.retrieval_hybrid:
            lex, note = _safe_lexical(session, brain_ids, question, cand_k)
            if lex:
                per_signal_seeds.append(lex)
                lexical_ran = True
                n_lexical = len(lex)
            if note:
                notes.append(note)
                lexical_note = note

        # Funnel counts: the quantitative "N found → M kept" story per stage. `selected` on the
        # source arms is simply how many that arm found; `candidates`→`selected` on fuse/rerank is the
        # real narrowing. All optional — None on any path that doesn't record them.
        stages: list[RetrievalStage] = [
            RetrievalStage(name="vector", ran=vector_ran, detail="; ".join(vector_notes),
                           selected=n_vector),
        ]
        if settings.retrieval_hybrid:
            stages.append(RetrievalStage(name="lexical", ran=lexical_ran, detail=lexical_note,
                                         selected=n_lexical))
        non_empty = [lst for lst in per_signal_seeds if lst]
        fuse_in = sum(len(lst) for lst in non_empty)
        fuse_unique = _unique_seed_count(non_empty)
        stages.append(RetrievalStage(name="fuse", ran=bool(non_empty),
                                     candidates=fuse_in, selected=fuse_unique))

        # Adaptive gate — PER PARTITION (each partition decides for its own arms; a remote partition
        # can only see its own signal, so this is where the decision must live).
        if settings.retrieval_gate:
            gate = retrieval_gate(question, per_signal_seeds,
                                  agreement_topk=settings.gate_agreement_topk,
                                  agreement_min=settings.gate_agreement_min)
            stages.append(RetrievalStage(name="gate", ran=True, detail=gate.reason))
        else:
            gate = GateDecision(rerank=True, ppr=True, reason="gate off (all permitted)")
            stages.append(RetrievalStage(name="gate", ran=False, detail="gate off (all permitted)"))

        # Reranker — PER PARTITION (re-reads raw passage text; the reason contributions carry text).
        if self._reranker_override is None:
            reranker_model = _primary_brain_reranker(session, brain_ids)
        elif self._reranker_override in ("", "off"):
            reranker_model = ""
        else:
            reranker_model = self._reranker_override
        # Resolve via the reranker-builder seam, threading THIS partition's session through so
        # an installed managed builder can read its armed tenant + return a tenant-stamping reranker.
        # No builder installed (OSS default) → byte-identical to the old get_reranker(model, settings).
        reranker = _pipeline.build_reranker_for(reranker_model, settings, session)
        rerank_model_used = ""   # the reranker model that ACTUALLY ran (named in `models` — "" = didn't)
        if reranker is not None and non_empty:
            fused = rrf_merge(non_empty, k=cand_k)
            rerank_in = len(fused)
            if not gate.rerank:
                seeds = fused[:settings.retrieval_seed_k]
                notes.append("reranker skipped by gate")
                stages.append(RetrievalStage(name="rerank", ran=False,
                                             detail=f"skipped by gate ({gate.reason})",
                                             candidates=rerank_in, selected=len(seeds)))
            elif _rerank_worthwhile(fused, settings):
                seeds, rnote = _safe_rerank(reranker, question, fused, settings.retrieval_seed_k)
                if rnote:
                    notes.append(rnote)
                    stages.append(RetrievalStage(name="rerank", ran=False, detail=rnote,
                                                 candidates=rerank_in, selected=len(seeds)))
                else:
                    notes.append(f"reranked ({reranker.mode})")
                    rerank_model_used = reranker.model_id
                    stages.append(RetrievalStage(name="rerank", ran=True, detail=reranker.mode,
                                                 candidates=rerank_in, selected=len(seeds)))
            else:
                seeds = fused[:settings.retrieval_seed_k]
                stages.append(RetrievalStage(name="rerank", ran=False, detail="skipped (pool<=seed_k)",
                                             candidates=rerank_in, selected=len(seeds)))
        else:
            fused_all = rrf_merge(non_empty, k=cand_k) if non_empty else []
            seeds = fused_all[:settings.retrieval_seed_k]
            stages.append(RetrievalStage(name="rerank", ran=False, detail="off",
                                         candidates=len(fused_all), selected=len(seeds)))

        # Graph walk — PER PARTITION, scoped to this partition's brains only. Additive promotions
        # (bridge chunks) join THIS partition's seeds. A partition can only walk its own graph.
        # Vector node-seeding: thread the seed chunks' embeddings so a synonym/paraphrase-referenced entity is seeded
        # by cosine nearness too (UNIONed with substring hits inside nodes_for_chunks), not silently
        # lost. Brain-scoped, and only fetched when vector seeding is on.
        seed_embeddings: list[list[float]] = []
        if settings.retrieval_seed_vector:
            from stoa.models import Chunk
            seed_chunk_ids = [uuid.UUID(s.ref_id) for s in seeds if s.kind == "chunk"]
            if seed_chunk_ids:
                rows = session.execute(
                    select(Chunk.embedding)
                    .where(Chunk.brain_id.in_(brain_ids))
                    .where(Chunk.id.in_(seed_chunk_ids))
                ).scalars().all()
                seed_embeddings = [list(e) for e in rows if e is not None]
        # Per-embedder auto-calibration: resolve THIS partition's per-brain vector-seed ceiling
        # (calibrated `seed_max_distance` when the brain has one, else Settings). Cosine geometry is
        # per-embedder, so the fixed 0.25 default is INERT on a "hot" embedder (bge-small) — synonym
        # node-seeding silently degrades to substring-only there. Resolved per brain so a calibrated
        # brain never loosens a co-queried NULL/Titan brain (NULL → Settings → byte-identical). Only
        # computed when vector seeding will actually run (there are seed embeddings to match).
        seed_max_by_brain: dict[uuid.UUID, float] | None = None
        if settings.retrieval_seed_vector and seed_embeddings:
            from stoa.calibration import resolve_brain_thresholds
            from stoa.models import Brain
            seed_max_by_brain = {
                bid: resolve_brain_thresholds(session.get(Brain, bid), settings)[3]
                for bid in brain_ids
            }
        seed_node_ids = nodes_for_chunks(session, brain_ids, [s.text for s in seeds],
                                         chunk_embeddings=seed_embeddings, settings=settings,
                                         seed_max_distance_by_brain=seed_max_by_brain)
        if settings.retrieval_ppr and gate.ppr:
            from stoa.retrieval.walk import smart_graph_walk
            candidate_pool = rrf_merge(non_empty, k=cand_k) if non_empty else []
            walk = smart_graph_walk(session, settings, brain_ids, seed_node_ids,
                                    candidate_pool=candidate_pool, existing_seeds=seeds,
                                    query=question)
            graph_nodes = walk.graph_nodes
            if walk.promoted_seeds:
                seeds = seeds + walk.promoted_seeds
            if walk.note:
                notes.append(walk.note)
            stages.append(RetrievalStage(name="graph_walk", ran=True, detail=walk.stage_detail))
        else:
            graph_nodes = expand_graph(session, brain_ids, seed_node_ids,
                                       depth=settings.retrieval_graph_depth)
            _why = "ppr off" if not settings.retrieval_ppr else f"gate skipped ({gate.reason})"
            stages.append(RetrievalStage(name="graph_walk", ran=settings.retrieval_graph_depth > 0,
                                         detail=f"depth={settings.retrieval_graph_depth} ({_why})"))

        # Resolve provenance for the final seeds LOCALLY (one query) so the contribution is fully
        # self-contained — the coordinator never touches this session again.
        source_by_chunk = self._resolve_source_by_chunk(seeds)
        # Models used by THIS partition: the anchor embedder that searched by meaning, and the
        # reranker — but ONLY when one actually ran (a role is OMITTED, not blanked, when it didn't).
        # The coordinator adds the CHAT model (which it owns) to complete the map.
        models: dict[str, str] = {}
        anchor_embed = grouping.groups[0][0] if grouping.groups else "(default)"
        if anchor_embed == "(default)":
            anchor_embed = llm.embedding_model_id
        if anchor_embed:
            models["embed"] = anchor_embed
        if rerank_model_used:
            models["rerank"] = rerank_model_used
        return RetrievalContribution(
            seeds=seeds, graph_nodes=graph_nodes, source_by_chunk=source_by_chunk,
            brain_names={str(k): v for k, v in grouping.names.items()},
            notes=notes, stages=stages, embedder_note=grouping.note, models=models,
            seed_node_ids=[str(nid) for nid in seed_node_ids])

    def _resolve_source_by_chunk(self, seeds: list[SeedHit]) -> dict[str, tuple[str, int]]:
        from stoa.models import Chunk
        chunk_ids = [uuid.UUID(s.ref_id) for s in seeds if s.kind == "chunk"]
        out: dict[str, tuple[str, int]] = {}
        if not chunk_ids:
            return out
        for cid, sid, ordinal in self._session.execute(
            select(Chunk.id, Chunk.source_id, Chunk.ordinal).where(Chunk.id.in_(chunk_ids))
        ):
            out[str(cid)] = (str(sid), int(ordinal or 0))
        return out


def fuse_contributions(contributions: list[RetrievalContribution], *, settings: Settings,
                       llm: LLMProvider, question: str, candidate_k: int | None = None,
                       public_origin: str = "",
                       extra_notes: list[str] | None = None) -> Retrieval:
    """Coordinator: RRF-fuse the per-partition contributions BY RANK and synthesize the SAME
    `Retrieval` shape the pre-seam single-session retrieve() returned — WITHOUT a session (all data
    is carried). Reuses the shared `build_sources_from_map` / `_build_trace_from_map` cores so the
    provenance/trace assembly is identical to the today-path (no duplicated logic).

    Stage-name discipline (the byte-identical requirement):
      * ONE contribution (the OSS DEFAULT: one LocalPartition over all brain_ids) → emit that
        partition's stages VERBATIM (`vector`/`fuse`/`gate`/`rerank`/`graph_walk`) + `assemble`.
        No `pN:` prefix, no `fuse_partitions` stage — so the existing suite's `s.name == "gate"` /
        `stages[0].name == "vector"` assertions hold. `rrf_merge`'s single-list fast path leaves the
        seed order untouched → byte-identical citations/sources/prompt/context (proven).
      * MULTIPLE contributions (cross-tenant / federated) → tag each partition's stages `pN:<name>`
        + append a `fuse_partitions` marker, so the trace is honest about the fan-out.

    `extra_notes` carries coordinator-level notes (e.g. a dropped/timed-out partition from the
    resilient fan-out) so a skipped knowledge source is SURFACED in retrieval_note, never silent.
    """
    cand_k = candidate_k if candidate_k is not None else settings.retrieval_candidate_k
    cand_k = max(cand_k, settings.retrieval_seed_k)
    single = len(contributions) == 1

    seed_lists = [c.seeds for c in contributions if c.seeds]
    if single:
        # Single contribution (the OSS default = one LocalPartition over all brain_ids): hand its
        # seeds to assemble_context UNTRUNCATED, exactly as the pre-batch retrieve() did — the token
        # budget is the only limiter. Do NOT route through rrf_merge(k=cand_k): a local partition can
        # only ever emit <= cand_k seeds (base = fused[:seed_k], promoted drawn from the same
        # <= cand_k candidate pool), so it's a no-op today — BUT a future partition impl (e.g. a
        # remote partition returning its own enriched seed set) could return > cand_k, and clipping
        # here would SILENTLY drop authorized seeds. Fast-pathing the single case keeps the default
        # provably byte-identical AND removes the latent trap. (Fusion width only matters when there
        # are multiple lists to fuse.)
        fused_seeds = seed_lists[0] if seed_lists else []
    else:
        fused_seeds = rrf_merge(seed_lists, k=cand_k) if seed_lists else []

    # Merge each partition's own graph context (dedupe by node_id, preserve first-seen order). In
    # OSS today brains never share cross-brain edges, so this union == today's joint walk over the
    # same brains; see the module note on the cross-partition-edge boundary.
    graph_nodes: list[GraphContextNode] = []
    seen_nodes: set[str] = set()
    for c in contributions:
        for gn in c.graph_nodes:
            if gn.node_id in seen_nodes:
                continue
            seen_nodes.add(gn.node_id)
            graph_nodes.append(gn)

    brain_names: dict[str, str] = {}
    for c in contributions:
        brain_names.update(c.brain_names)
    source_by_chunk: dict[str, tuple[str, int]] = {}
    for c in contributions:
        source_by_chunk.update(c.source_by_chunk)
    # Union each partition's seeded node ids (dedupe, preserve first-seen order) — for the single-
    # partition OSS default this is just that partition's list; multi-partition fan-out concatenates.
    seed_node_ids: list[str] = []
    _seen_seed_nodes: set[str] = set()
    for c in contributions:
        for nid in c.seed_node_ids:
            if nid not in _seen_seed_nodes:
                _seen_seed_nodes.add(nid)
                seed_node_ids.append(nid)

    _chat_model_id = llm.for_task(Task.CHAT).inference_model_id
    context = assemble_context(fused_seeds, graph_nodes,
                               budget_tokens=settings.context_budget_tokens,
                               model_id=_chat_model_id or None, brain_names=brain_names)
    prompt = build_answer_prompt(question, context)

    sources = build_sources_from_map(context.citations, source_by_chunk,
                                     public_origin=public_origin)
    # Models used: merge each partition's own (embed/rerank), then add the CHAT model the
    # coordinator owns (it resolves the synthesis provider). A role is only present when it ran.
    models: dict[str, str] = {}
    for c in contributions:
        models.update(c.models)
    if _chat_model_id:
        models["chat"] = _chat_model_id
    trace = _build_trace_from_map(fused_seeds, graph_nodes, source_by_chunk,
                                  depth=settings.retrieval_graph_depth, brain_names=brain_names,
                                  models=models, seed_node_ids=seed_node_ids)

    # Stage assembly: verbatim for the single-partition default (byte-identical trace stages), tagged
    # + fuse-marked for the multi-partition fan-out (honest transparency of the seam).
    merged_stages: list[RetrievalStage] = []
    if single:
        merged_stages.extend(contributions[0].stages)
        merged_stages.append(RetrievalStage(name="assemble", ran=True))
    else:
        for i, c in enumerate(contributions):
            for st in c.stages:
                merged_stages.append(RetrievalStage(name=f"p{i}:{st.name}", ran=st.ran,
                                                    detail=st.detail))
        merged_stages.append(RetrievalStage(name="fuse_partitions", ran=len(seed_lists) > 1,
                                            detail=f"{len(contributions)} partitions, rrf-by-rank"))
        merged_stages.append(RetrievalStage(name="assemble", ran=True))
    trace.stages = merged_stages

    notes: list[str] = list(extra_notes or [])
    for c in contributions:
        notes.extend(c.notes)
    embedder_note = next((c.embedder_note for c in contributions if c.embedder_note), "")
    return Retrieval(prompt=prompt, context=context, citations=context.citations,
                     embedder_note=embedder_note, retrieval_note="; ".join(notes),
                     sources=sources, trace=trace)
