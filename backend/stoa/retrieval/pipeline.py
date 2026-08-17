from __future__ import annotations

import concurrent.futures
import logging
import uuid
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from stoa.retrieval.partitions import RetrievalContribution, RetrievalPartition

from stoa.api.spend import SpendExceeded
from stoa.config import Settings
from stoa.db import tenant_scope
from stoa.log_safety import _safe_log_summary
from stoa.events import record_event
from stoa.models import Page
from stoa.providers.llm import LLMProvider
from stoa.providers.reranker import (
    RerankerProvider,
    RerankerUnavailable,
    build_reranker_for,
)
from stoa.retrieval.assemble import assemble_context
from stoa.retrieval.gate import retrieval_gate, GateDecision
from stoa.retrieval.graph import expand_graph, nodes_for_chunks
from stoa.retrieval.schemas import (
    AnswerSource,
    ChatAnswer,
    GraphContextNode,
    Retrieval,
    RetrievalStage,
    RetrievalTrace,
    SeedChunk,
    SeedHit,
    TraceConcept,
)
from stoa.retrieval.synthesize import build_answer_prompt
from stoa.retrieval.lexical import lexical_search
from stoa.retrieval.vector import vector_search

log = logging.getLogger(__name__)

# Per-partition wall-clock timeout (seconds) for the MULTI-partition fan-out ONLY. A partition that
# doesn't return within this budget is dropped to a logged gap so ONE slow/wedged partition (a remote
# MCP partition, a distant tenant DB) never wedges the whole ask — the survivors still answer.
# Module-level so tests can shorten it; the default single-partition path never touches this (it runs
# INLINE, no thread, no timeout — the OSS byte-identical path adds zero latency/threading).
PARTITION_TIMEOUT_S = 30.0
# Max partitions fanned out concurrently (bounded so a wide cross-tenant query can't exhaust threads).
PARTITION_MAX_CONCURRENCY = 8


class PartitionConfigError(Exception):
    """A partition cannot be OPERATED because it is mis/under-configured (NOT a transient failure): e.g.
    a per-owner partition whose owning tenant has no usable provider key to embed the query on.
    Distinct from a timeout / a transient backend error, which _run_partitions drops to a
    survivor-preserving gap. A config error means the source can NEVER answer as-configured, so:
      * a LONE partition (`len(partitions) == 1`) → the ask has NO survivor to fall back to, so
        _run_partitions RE-RAISES this (fail LOUD) rather than returning a silent empty answer that
        looks like "nothing found" — a keyless brain must not masquerade as an empty brain.
      * a MULTI-partition ask → the misconfigured source is skipped with a DISTINCT config note (not the
        generic "unavailable" gap), and the correctly-configured survivors still answer.
    ADDITIVE + OSS-INERT: the OSS engine never raises this (its single INLINE partition path never
    enters _run_partitions); only an installed per-owner partition builder raises it."""


def _build_trace(session: Session, seeds: list[SeedHit], graph_nodes: list[GraphContextNode],
                 depth: int, brain_names: dict[str, str] | None = None) -> RetrievalTrace:
    """Session-backed trace builder: resolve seed chunk ids → source ids from the DB (one read), then
    delegate to the session-free `_build_trace_from_map`. Kept as the entry point for the today-path
    (retrieve) + eval; the partition coordinator carries a pre-resolved map and calls the `_from_map`
    core directly, so there is ONE trace-assembly implementation."""
    from stoa.models import Chunk
    chunk_ids = [uuid.UUID(s.ref_id) for s in seeds if s.kind == "chunk"]
    source_by_chunk: dict[str, tuple[str, int]] = {}
    if chunk_ids:
        # Trace only needs the source id (not the ordinal); ordinal is a throwaway 0 here. Selecting
        # exactly (id, source_id) keeps the 2-tuple shape the eval unit-test's fake session returns.
        for cid, sid in session.execute(
            select(Chunk.id, Chunk.source_id).where(Chunk.id.in_(chunk_ids))
        ):
            source_by_chunk[str(cid)] = (str(sid), 0)
    return _build_trace_from_map(seeds, graph_nodes, source_by_chunk, depth=depth,
                                 brain_names=brain_names)


def _build_trace_from_map(seeds: list[SeedHit], graph_nodes: list[GraphContextNode],
                          source_by_chunk: dict[str, tuple[str, int]], *, depth: int,
                          brain_names: dict[str, str] | None = None,
                          models: dict[str, str] | None = None,
                          seed_node_ids: list[str] | None = None) -> RetrievalTrace:
    """Session-FREE trace core: resolve seed chunk refs → source ids from the PRE-RESOLVED
    `source_by_chunk` map (chunk-id str → (source-id str, ordinal)), union with the graph nodes'
    claim-provenance sources for the context set, and collect the seed chunk texts + traversed
    concepts. Shared by the today-path (via `_build_trace`) and the partition coordinator so a remote
    partition's carried map builds the identical trace with NO session.

    `brain_names` maps brain-id (str) → display name; used to attribute each seed chunk + traversed
    concept to its brain for the multi-brain trace view. All ids/text come from the passed-in
    `seeds`/`graph_nodes`, which retrieve() already scoped to the caller's authorized brains."""
    names = brain_names or {}
    seed_source_ids: list[str] = []
    seen: set[str] = set()
    for s in seeds:
        if s.kind != "chunk":
            continue
        resolved = source_by_chunk.get(s.ref_id)
        if resolved is None:
            continue
        key = resolved[0]
        if key not in seen:
            seen.add(key)
            seed_source_ids.append(key)
    # context sources = seed sources (rank-ordered, best-first) FIRST, then the additional sources
    # the graph walk reached, appended. NOT alphabetical: recall_at_k takes the top-k, so the order
    # must be retrieval-rank so context_recall is a true superset-recall of seed_recall (freeze-run
    # finding — alphabetical sort truncated gold out of the top-k window on a many-source corpus).
    _seed_set = set(seed_source_ids)
    extra = [s for s in dict.fromkeys(  # preserve first-seen order, dedupe across graph nodes
                gid for gn in graph_nodes for gid in gn.source_ids)
             if s not in _seed_set]
    context_ordered = seed_source_ids + extra
    seed_chunks: list[SeedChunk] = []
    _seen_chunks: set[tuple[str, str]] = set()
    for s in seeds:
        if s.kind != "chunk":
            continue
        key = (s.source_title, s.text)
        if key in _seen_chunks:
            continue
        _seen_chunks.add(key)
        seed_chunks.append(SeedChunk(source_title=s.source_title, text=s.text,
                                     brain_id=s.brain_id,
                                     brain_name=names.get(s.brain_id, ""),
                                     score=s.score))
    # Traversed concepts (best-first), deduped by node — the real graph nodes the walk reached.
    concepts: list[TraceConcept] = []
    _seen_nodes: set[str] = set()
    for gn in graph_nodes:
        if gn.node_id in _seen_nodes:
            continue
        _seen_nodes.add(gn.node_id)
        concepts.append(TraceConcept(name=gn.name, type=gn.type, brain_id=gn.brain_id,
                                     brain_name=names.get(gn.brain_id, "")))
    return RetrievalTrace(seed_source_ids=seed_source_ids,
                          context_source_ids=context_ordered, graph_depth=depth,
                          seed_node_ids=list(seed_node_ids or []),
                          seed_chunk_texts=seed_chunks, concepts=concepts,
                          models=(models or None))


def _chat_scoped_llm(session: Session, llm: LLMProvider, brain_ids: list[uuid.UUID],
                     chat_model: str | None = None) -> LLMProvider:
    """Scope the synthesis (CHAT) provider to the primary brain's inference overrides, then apply an
    optional per-request `chat_model` on top (it wins, for this one call). Returns the same provider
    when there are no brains/overrides and no per-request model."""
    scoped = llm
    if brain_ids:
        from stoa.ingest.brain_models import brain_scoped_llm
        from stoa.models import Brain
        primary = session.get(Brain, brain_ids[0])
        if primary is not None:
            scoped = brain_scoped_llm(llm, primary)
    if chat_model:
        from stoa.providers.models import Task
        scoped = scoped.with_task_overrides({Task.CHAT: chat_model})
    return scoped


# REQUESTER-SYNTHESIS seam. answer() must decide WHOSE provider synthesizes the
# answer, separately from WHICH brains are retrieved. In OSS/self-host there is one user, so "the
# requester" IS the brain's owner and synthesis scopes to brain_ids[0]'s chat config — today's
# behavior, byte-identical. A multi-tenant deployment needs a different answer: a cross-tenant query
# retrieves from brains owned by several tenants, but the answer must be GENERATED on the REQUESTER's
# credentials ("requester pays synthesis"), NOT the primary brain owner's. Baking brain_ids[0]
# scoping into answer() would foreclose that — so synthesis-provider resolution is a hook.
#
#   requester-pays rule (an optional deployment layer's concern, documented here so the seam's intent
#   is legible):
#     • requester pays synthesis — the tenant who ASKED is charged for the generation call, resolved
#       from their identity/keys, regardless of which tenants own the retrieved brains.
#     • free-collaborator (owner) EXCEPTION — a portal collaborator querying a shared brain generates
#       on the OWNER's keys (owner-pays, capped) instead. The installed resolver decides which applies
#       from the identity/tenant it recognizes; the ENGINE only provides the CHOKEPOINT + a no-op
#       default. Same cap-subject-neutral discipline as api.spend (don't bake a subject into the seam).
#
# Signature mirrors _chat_scoped_llm exactly — (session, llm, brain_ids, chat_model) → LLMProvider —
# so the default resolver simply IS _chat_scoped_llm and the OSS path is unchanged. Not a ContextVar:
# one process-wide hook, same scope rationale as api.deps._llm_resolver / api.spend._spend_gate.
_synthesis_llm_resolver: "Callable[[Session, LLMProvider, list[uuid.UUID], str | None], LLMProvider] | None" = None


def set_synthesis_llm_resolver(
        fn: "Callable[[Session, LLMProvider, list[uuid.UUID], str | None], LLMProvider] | None") -> None:
    """Install (or clear, with None) the requester-synthesis resolver. An optional deployment layer can
    install a resolver that returns the REQUESTER's provider (requester-pays / owner-pays exception); the
    default None keeps the OSS engine's brain_ids[0] scoping (_chat_scoped_llm) — byte-identical."""
    global _synthesis_llm_resolver
    _synthesis_llm_resolver = fn


def _synthesis_llm(session: Session, llm: LLMProvider, brain_ids: list[uuid.UUID],
                   chat_model: str | None = None) -> LLMProvider:
    """Resolve the provider that SYNTHESIZES this answer (the synthesis chokepoint). No resolver installed
    (OSS / self-host) → today's primary-brain scoping (_chat_scoped_llm), byte-identical. An installed
    resolver answers "whose credentials generate?" per request. The resolver is trusted
    to honor the per-request `chat_model`; the default does."""
    resolver = _synthesis_llm_resolver
    if resolver is not None:
        return resolver(session, llm, brain_ids, chat_model)
    return _chat_scoped_llm(session, llm, brain_ids, chat_model)


# Partition-builder seam. An optional deployment layer can install a builder that decomposes an
# authorized cross-brain ask into per-owner partitions (each its own session/txn/tenant GUC). Default
# None = today's inline single LocalPartition over all brain_ids (byte-identical). Mirrors
# _synthesis_llm_resolver's global-hook shape.
_partition_builder: "Callable[[Session, object, list[uuid.UUID]], list[RetrievalPartition] | None] | None" = None  # None => inline single-partition


def set_partition_builder(
        fn: "Callable[[Session, object, list[uuid.UUID]], list[RetrievalPartition] | None] | None") -> None:
    """Install (or clear, with None) the per-owner partition builder. Default None keeps the engine's
    inline single-session retrieval (byte-identical single-user)."""
    global _partition_builder
    _partition_builder = fn


def build_partitions_for(*, session, ident, brain_ids) -> "list[RetrievalPartition] | None":
    """The routes call this to get partitions (or None) for a request. None builder OR a builder that
    returns None => None => answer()/retrieve() take today's inline single-partition path."""
    b = _partition_builder
    return b(session, ident, brain_ids) if b is not None else None


# Write-tenant seam. record_answer writes to brain_ids[0] (which may be a SHARED
# brain owned by another tenant). This seam RESOLVES the write tenant — the PRIMARY brain's owner,
# not the requester's — so the terminal write lands in the right tenant. BOTH terminal-write
# paths wrap record_answer in tenant_scope(resolve_write_tenant(...)): the STREAMING path's DETACHED
# post-request session (chat.py _ask_event_stream) AND the BLOCKING path's request session (answer(),
# after the gap-note read, so the SET-LOCAL-persistence has no follow-on read to pollute).
# Without this a write-granted collaborator's ask on a SHARED brain would stamp the owner's content into
# the REQUESTER's tenant (the ambient session is armed to the requester). Default None = no-op
# (byte-identical single-user).
_write_tenant_resolver: "Callable[[Session, list[uuid.UUID]], uuid.UUID | None] | None" = None


def set_write_tenant_resolver(fn: "Callable[[Session, list[uuid.UUID]], uuid.UUID | None] | None") -> None:
    """Install (or clear, with fn=None) the write-tenant resolver. An optional deployment layer sets this
    to resolve the PRIMARY brain's owner-tenant so record_answer's Event/Page lands in the right tenant;
    the default None keeps the engine a no-op (byte-identical single-user)."""
    global _write_tenant_resolver
    _write_tenant_resolver = fn


def resolve_write_tenant(*, session: "Session", brain_ids: "list[uuid.UUID]") -> "uuid.UUID | None":
    """Resolve the tenant the terminal write (record_answer) must be scoped to. No resolver installed
    (OSS / self-host) → None → tenant_scope(...) is a documented no-op (byte-identical). An installed
    resolver returns the PRIMARY brain's owner-tenant, even when brain_ids[0] is a
    SHARED brain owned by another tenant, so the Event/Page is stamped to the right tenant."""
    r = _write_tenant_resolver
    return r(session, brain_ids) if r is not None else None


# Write-embed seam. record_answer's file-back embed runs on the REQUESTER's synthesis provider
# by default — but on a SHARED brain the write is already tenant_scoped to the PRIMARY brain's OWNER, so
# the embed COMPUTE should run on the OWNER's key too (a brain's writes run on its owner's
# key). This seam resolves WHOSE provider embeds the filed page, separately from which brains are read
# and whose provider synthesizes. Default None = today's `chat_llm` (byte-identical single-user, where
# the requester IS the owner). Mirrors _write_tenant_resolver's global-hook shape (the write-embed
# provider pairs with the write-TENANT scope: same owner, one for the DB row's tenant, one for the key).
_write_embed_resolver: "Callable[[Session, list[uuid.UUID], LLMProvider], LLMProvider] | None" = None


def set_write_embed_resolver(
        fn: "Callable[[Session, list[uuid.UUID], LLMProvider], LLMProvider] | None") -> None:
    """Install (or clear, with None) the write-embed resolver. An optional deployment layer sets this to
    return the PRIMARY brain's OWNER provider (built under the armed write-tenant scope) so the filed-back
    Page embeds on — and bills — the owner's key; the default None keeps the engine embedding on the
    synthesis provider (byte-identical single-user)."""
    global _write_embed_resolver
    _write_embed_resolver = fn


def resolve_write_embed_llm(session: "Session", brain_ids: "list[uuid.UUID]",
                            default_llm: LLMProvider) -> LLMProvider:
    """Resolve the provider that EMBEDS the filed-back Page. No resolver installed (OSS / self-host) →
    returns `default_llm` verbatim (the synthesis provider) → byte-identical. An installed resolver
    returns the PRIMARY brain's OWNER provider (built on the owner's key under the armed write scope), so
    a shared-brain file-back embeds on the owner's key, not the asker's. The resolver is called INSIDE
    the terminal write's tenant_scope block (so a vault-backed build reads the owner's key correctly)."""
    r = _write_embed_resolver
    return r(session, brain_ids, default_llm) if r is not None else default_llm


def _safe_vector(session, brain_ids, qvec, k):
    """Vector arm, fail-open: any error -> empty list (degrade to other signals). Returns
    (hits, note): note is '' on success or a short reason on failure."""
    try:
        return vector_search(session, brain_ids, qvec, k=k), ""
    except Exception as exc:  # provider/DB error must not sink retrieval
        return [], f"semantic search unavailable ({type(exc).__name__})"


def _safe_lexical(session, brain_ids, query, k):
    """Lexical arm, fail-open: any error -> empty list + a note (degrade to semantic-only)."""
    try:
        return lexical_search(session, brain_ids, query, k=k), ""
    except Exception as exc:
        return [], f"keyword (lexical) search unavailable ({type(exc).__name__}) — semantic-only"


def _rerank_worthwhile(fused: list[SeedHit], settings: Settings) -> bool:
    """Cheap, zero-tuning structural guard: only rerank when there is a funnel to
    narrow — the fused pool is larger than the final seed_k (and has >1 candidate). Otherwise
    reranking can only add latency/cost or harm with nothing to reorder."""
    return len(fused) > max(1, settings.retrieval_seed_k)


def _primary_brain_reranker(session: Session, brain_ids: list[uuid.UUID]) -> str:
    """The reranker model id of the primary (first) brain — mirrors how _chat_scoped_llm scopes the
    chat model to brain_ids[0]. "" when there are no brains or none is configured."""
    if not brain_ids:
        return ""
    from stoa.models import Brain
    primary = session.get(Brain, brain_ids[0])
    return (primary.reranker_model_id or "") if primary is not None else ""


def _safe_rerank(reranker: RerankerProvider, query: str, fused: list[SeedHit],
                 top_n: int) -> tuple[list[SeedHit], str]:
    """Reranker arm, fail-open (mirrors _safe_lexical): a genuine reranker FAILURE → the RRF-ordered
    fused[:top_n] + a friendly, actionable note. Never fails open a SpendExceeded cap rejection (below)."""
    try:
        return reranker.rerank(query, fused, top_n), ""
    except RerankerUnavailable as exc:
        return fused[:top_n], f"reranker unavailable — {exc}"
    except SpendExceeded:
        # a cap rejection is not a reranker failure — let it propagate to the clean 402 (mirrors the
        # LLM seam), never fail-open it into a degraded note. Must come BEFORE the broad
        # except: SpendExceeded subclasses Exception, so the broad handler would otherwise swallow it
        # into "reranker unavailable (SpendExceeded)" and the 402 would never reach the user.
        raise
    except Exception as exc:  # noqa: BLE001 — a reranker bug must never break an answer
        return fused[:top_n], f"reranker unavailable ({type(exc).__name__})"


def _run_partitions(partitions: "list[RetrievalPartition]", question: str,
                    candidate_k: int) -> tuple[list["RetrievalContribution"], list[str]]:
    """Fan out over EXPLICIT partitions with bounded concurrency + a per-partition timeout, dropping
    any failure/timeout to a LOGGED gap (resiliency principle: a dead partition never aborts the
    ask — the survivors still answer). Returns (surviving contributions IN INPUT ORDER, failure notes).

    Concurrency + timeout matter for the multi-partition reality where each partition is a
    SEPARATE backend (a distant tenant DB, a remote MCP partition) on its OWN connection — one slow
    or dead backend must not wedge the ask, and N backends should be hit in parallel, not serially.
    Each partition is expected to be self-contained on its own credentials/connection (the boundary's
    contract); the OSS default never reaches here (it's the single INLINE partition below)."""
    contributions: list[RetrievalContribution | None] = [None] * len(partitions)
    notes: list[str] = []
    max_workers = min(len(partitions), PARTITION_MAX_CONCURRENCY)
    # Manual lifecycle (not the `with` block): a hung partition's thread can't be interrupted, and
    # ThreadPoolExecutor.__exit__ would shutdown(wait=True) and BLOCK on it, re-wedging the very ask
    # the timeout exists to protect. Shut down wait=False + cancel pending so a dead partition never
    # holds the request; the orphaned worker exits on its own (a daemon-like leak, bounded by the
    # backend's own timeout — acceptable for a degraded path).
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)
    try:
        future_to_idx = {
            pool.submit(p.retrieve, question, candidate_k=candidate_k): i
            for i, p in enumerate(partitions)
        }
        for future, i in future_to_idx.items():
            try:
                contributions[i] = future.result(timeout=PARTITION_TIMEOUT_S)
            except concurrent.futures.TimeoutError:
                log.warning("retrieve: partition %d timed out after %.1fs; dropping to a gap",
                            i, PARTITION_TIMEOUT_S)
                notes.append(f"a knowledge source timed out and was skipped "
                             f"(partition {i}, >{PARTITION_TIMEOUT_S:.0f}s)")
            except PartitionConfigError as exc:
                # A config error (e.g. a keyless per-owner partition) is NOT a transient gap — the
                # source can never answer as-configured. If this is the LONE partition there is no
                # survivor to fall back to, so a silent empty answer would masquerade as "nothing found"
                # (a keyless brain looking like an empty brain). Re-raise → the ask fails LOUD. With
                # OTHER partitions present, skip it with a DISTINCT config note (not the generic
                # "unavailable" gap) so the survivors still answer but the misconfig is surfaced.
                if len(partitions) == 1:
                    log.warning("retrieve: the lone partition %d is misconfigured (%s); re-raising "
                                "(no survivor to fall back to)", i, type(exc).__name__)
                    raise
                log.warning("retrieve: partition %d is not configured (%s); skipping with a config note",
                            i, type(exc).__name__)
                notes.append(f"a knowledge source is not configured (partition {i})")
            except SpendExceeded:
                # A spend cap is NOT a dead/slow source (unlike a timeout or a partition bug) — it means
                # the ACCOUNT's hard budget is exhausted. So it ALWAYS re-raises — for BOTH the lone AND
                # the multi-partition fan-out — unlike PartitionConfigError (per-source → skippable when
                # OTHER partitions can answer). A cap is account-WIDE: degrading it to a "source skipped"
                # gap note would silently return a partial answer while hiding that the user hit a money
                # limit (violates no-silent-failures + the cap's whole purpose = stop spend AND tell the
                # user). So fail the whole ask LOUD → the 402 handler. MUST precede the broad `except
                # Exception` below (SpendExceeded subclasses Exception, which would otherwise swallow it
                # into a gap note). Mirrors _safe_rerank re-raising + the chat.py synthesis-path
                # precedent that surfaces SpendExceeded before its broad catch.
                raise
            except Exception as exc:  # noqa: BLE001 — one partition's failure must not sink the ask
                log.warning("retrieve: partition %d failed (%s); dropping to a gap",
                            i, type(exc).__name__)
                notes.append(f"a knowledge source was unavailable and was skipped "
                             f"(partition {i}, {type(exc).__name__})")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return [c for c in contributions if c is not None], notes


def retrieve(*, session: Session, settings: Settings, llm: LLMProvider,
             brain_ids: list[uuid.UUID], question: str,
             reranker_override: str | None = None,
             public_origin: str = "",
             partitions: "list[RetrievalPartition] | None" = None) -> Retrieval:
    """Read-only retrieval, now expressed over the location-agnostic PARTITION seam.

    Each partition retrieves for ITS OWN brains on ITS OWN credentials and returns a self-contained,
    enriched `RetrievalContribution` (ranked seeds WITH text + provenance + its own graph context);
    the coordinator (`fuse_contributions`) RRF-fuses the contributions BY RANK and assembles ONE
    answer. Brains are still grouped by their pinned embedder INSIDE each partition (correct across
    mixed embedders); a single group is identical to a plain single KNN.

      • `partitions=None` (the OSS / self-host DEFAULT) → build ONE `LocalPartition` over ALL
        brain_ids and run it INLINE (no thread, no timeout), then fuse. The single-contribution fuse
        hands its seeds to assemble_context UNTRUNCATED (token-budget-only, exactly like the pre-seam
        path) — so it is BYTE-IDENTICAL to the pre-seam single-session path; the full existing
        retrieval suite passing unchanged is that proof. Zero added latency/threading. (Rank-fusion
        width only applies when fusing ≥2 partitions — the multi-partition path below.)
      • `partitions=[...]` (the cross-tenant / federated path) → fan out with bounded
        concurrency + a per-partition timeout, DROPPING any failed/hung partition to a logged gap
        (a dead partition ≠ a dead ask), then fuse the survivors.
    """
    from stoa.retrieval.partitions import LocalPartition, fuse_contributions
    # Widen the per-signal pool so fusion (and the reranker) has room; guard against a misconfigured
    # candidate_k < seed_k silently under-populating the pool (no-silent-failures). Passed to both the
    # partition(s) and the coordinator so the pool width is one value, not two that could drift.
    candidate_k = max(settings.retrieval_candidate_k, settings.retrieval_seed_k)

    if partitions is None:
        # DEFAULT: one local partition over all brain_ids, INLINE. This IS the byte-identical path.
        local = LocalPartition(session, brain_ids, llm, settings, reranker_override=reranker_override)
        contributions = [local.retrieve(question, candidate_k=candidate_k)]
        extra_notes: list[str] = []
    else:
        contributions, extra_notes = _run_partitions(partitions, question, candidate_k)

    return fuse_contributions(contributions, settings=settings, llm=llm, question=question,
                              candidate_k=candidate_k, public_origin=public_origin,
                              extra_notes=extra_notes)


def synthesize_stream(llm: LLMProvider, retrieval: Retrieval) -> Iterator[str]:
    """Generation primitive: yield the model's text deltas for the retrieval prompt."""
    yield from llm.stream(retrieval.prompt)


def record_answer(*, session: Session, brain_ids: list[uuid.UUID], question: str, text: str,
                  file_back: bool, file_back_title: str, llm: LLMProvider,
                  actor_id: uuid.UUID | None = None,
                  embed_llm: LLMProvider | None = None) -> None:
    """The only mutating step. Logs a query Event for the first brain (no-op when brain_ids is
    empty); optionally files the answer back as a page (only when file_back AND non-empty text).
    Caller decides whether/when to invoke it.

    `actor_id` stamps WHO asked (attribution on a shared brain) — the acting identity's row
    id, resolved by the caller from current_identity (None in none-mode). The verbatim question is
    control-char-sanitized before storage (anti log-spoof).

    `embed_llm` (write-embed seam): the provider whose key EMBEDS the filed-back Page. The
    file-back write is already tenant_scoped to the PRIMARY brain's OWNER, so on a SHARED brain the
    embed COMPUTE should also run on the OWNER's key (a brain's writes run on its owner's
    key), not the requester's synthesis `llm`. The embed uses `embed_llm or llm`, so None (the OSS /
    self-host default) → `llm` → BYTE-IDENTICAL to before. An optional deployment layer passes the
    owner's provider (resolved via resolve_write_embed_llm)."""
    if not brain_ids:
        return
    # B₁: mint the query Event through the sealing chokepoint (hash-chain over the Event log).
    record_event(session, brain_id=brain_ids[0], kind="query", actor_id=actor_id,
                 summary=f"Q: {_safe_log_summary(question)}")
    if file_back and text:
        from stoa.ingest.pages import slugify
        from stoa.models import Brain
        from stoa.providers.embedder import BrainEmbedder
        title = file_back_title or question
        body = f"# {title}\n\n{text}\n"
        brain = session.get(Brain, brain_ids[0])
        # Embed on the WRITE-tenant (owner's) provider when supplied; None → the synthesis
        # `llm` (byte-identical single-user, where requester IS the owner).
        session.add(Page(brain_id=brain_ids[0], path=f"answers/{slugify(title)}.md",
                         kind="answer", body=body,
                         embedding=BrainEmbedder(embed_llm or llm, brain).embed(body)))
        # Attribute the fileback Event too — the actor is in scope and it's the same write.
        record_event(session, brain_id=brain_ids[0], kind="fileback", actor_id=actor_id,
                     summary=f"Filed back: {_safe_log_summary(title)}")


# How many trailing messages to read back for the working-context regeneration. Deliberately a small
# SUPERSET of build_working_context's own max_turns (3): the builder re-clips to its last `max_turns`
# internally, so reading a few extra pairs here is harmless headroom (it lets the builder see full
# user→assistant pairs and leaves slack if max_turns is ever raised) while still bounding the scan.
_RECENT_TURNS_READ = 6


def source_provenance_dicts(sources: list[AnswerSource]) -> list[dict]:
    """Map the pipeline's Source-keyed provenance (`AnswerSource[]`) → plain JSON-serializable dicts,
    the SAME shape the streaming `done` payload + AnswerOut.sources carry
    ({n:[int], source_id, source_title, brain_name, brain_id, stoa_url}). Used to persist the assistant
    turn's sources on its Message (reopened-provenance) from BOTH /ask call sites — the blocking
    answer() call below and chat.py's streaming finally — so a reopened thread renders the identical
    clickable [n] + Sources block as the live answer. The stoa_url is the server-built, boundary-
    validated deep-link, passed through byte-exact."""
    return [{"n": list(s.n), "source_id": s.source_id, "source_title": s.source_title,
             "brain_name": s.brain_name, "brain_id": s.brain_id, "stoa_url": s.stoa_url}
            for s in sources]


def record_conversation_turn(*, session: Session, conversation_id: uuid.UUID, brain_id: uuid.UUID,
                             question: str, answer_text: str, llm: LLMProvider,
                             actor_id: uuid.UUID | None = None,
                             sources: list[dict] | None = None) -> None:
    """Persist THIS turn into a conversation + regenerate its bounded working-context scratchpad.

    Two durable Message rows (role="user" = the RAW user question; role="assistant" = the answer) are
    appended to the conversation, then conv.working_context is regenerated from the last few (role,
    text) turns via build_working_context (one small LLM call; itself fail-open). Called inside the
    SAME tenant-scoped write step record_answer uses (blocking: inline after record_answer; streaming:
    the detached-session finally), so the turns land in the PRIMARY brain's owner-tenant like the query
    Event does. tenant_id/owner_id are stamped from the conversation (inert None in single-user).

    CALLER CONTRACT: flush record_answer's OWN pending writes (the query Event / file-back Page) to the
    outer transaction BEFORE calling this — see the callers. That keeps a record_answer WRITE failure on
    the answer path (correct attribution) instead of being swallowed by this function's broad handler
    and mislabeled "conversation turn persistence failed" (it would also let a savepoint rollback undo
    the answer's own query Event). This function's try/SAVEPOINT then wraps ONLY conversation work.

    `sources` (reopened-provenance): the ASSISTANT turn's SourceProvenance list — plain dicts
    ({n, source_id, source_title, brain_name, brain_id, stoa_url}, the SAME shape the live `done`
    payload / AnswerOut.sources carry) — stored on the assistant Message so a reopened thread renders
    clickable [n] + a Sources block. Stored ONLY on the assistant row; the user Message gets null.
    None → null (legacy / no-source answers render as today's inert prose). Display-only + firewall-safe:
    these are deep-links to the caller's OWN already-visibility-scoped retrieved content, never re-fed
    into retrieval/context. JSONB stores a list of plain dicts as-is; the whole write is inside the
    fail-open SAVEPOINT below, so a malformed `sources` just rolls back this turn — never breaks the answer.

    FAIL-OPEN, wholesale: a memory hiccup must NEVER break the user's answer (the answer already
    exists). The writes run inside a SAVEPOINT so a failure rolls back JUST this turn's rows and leaves
    the outer transaction usable — the answer is returned regardless. `question` is the RAW question:
    the conversation-framing wrapper is question-shaping only and is NEVER persisted (FIREWALL)."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import func

    from stoa.models import Conversation, Message
    from stoa.retrieval.conversation import build_working_context, summarize_thread_title
    try:
        with session.begin_nested():  # SAVEPOINT: isolate this turn's writes from the answer's txn
            conv = session.get(Conversation, conversation_id)
            if conv is None:
                return  # deleted between the pre-request check and the write — nothing to persist
            # Explicit, strictly-increasing created_at: Postgres now() is the TRANSACTION timestamp
            # (identical for both rows in one txn), so ordering the pair by created_at would be
            # undefined. A wall-clock stamp with the assistant one microsecond after the user keeps
            # (user → assistant) order deterministic, within this pair AND across turns.
            now = datetime.now(timezone.utc)
            common = dict(conversation_id=conv.id, brain_id=brain_id,
                          tenant_id=conv.tenant_id, owner_id=conv.owner_id)
            session.add(Message(role="user", text=question, created_at=now, **common))
            # Only the ASSISTANT turn carries provenance (the user turn's sources stays null).
            session.add(Message(role="assistant", text=answer_text, sources=sources,
                                created_at=now + timedelta(microseconds=1), **common))
            session.flush()  # make the new turns visible to the read below
            rows = session.execute(
                select(Message.role, Message.text)
                .where(Message.conversation_id == conv.id)
                .order_by(Message.created_at.desc())
                .limit(_RECENT_TURNS_READ)
            ).all()
            recent_turns = [(role, txt) for role, txt in reversed(rows)]  # oldest-first
            # build_working_context is itself fail-open (returns prev_context/"" on any LLM error) —
            # a regeneration hiccup degrades to the prior scratchpad, never raises.
            conv.working_context = build_working_context(
                prev_context=conv.working_context or "", recent_turns=recent_turns, llm=llm)
            # ONE-TIME summarized title (chat-history sidebar): on the FIRST turn ONLY, upgrade the
            # provisional (front-end query-derived) title to a concise LLM-generated topic label. The
            # first turn is unambiguous — a brand-new conversation's first record_conversation_turn
            # inserted exactly one user+assistant pair, so a total message count == 2 means "first
            # turn". Counting from the DB (not `rows`, capped at _RECENT_TURNS_READ) is exact and can
            # never mis-fire on a later turn, guaranteeing the title is set once and NEVER re-generated.
            # summarize_thread_title is itself fail-open (returns "" on empty input / any LLM error);
            # an empty return leaves conv.title as-is (keep the provisional title). No firewall
            # implication — the title is display-only, not context and never cited/fed back.
            message_count = session.execute(
                select(func.count()).select_from(Message).where(Message.conversation_id == conv.id)
            ).scalar_one()
            if message_count == 2:
                new_title = summarize_thread_title(question, answer_text, llm)
                if new_title:
                    conv.title = new_title
            # Stamp updated_at EXPLICITLY on every turn: onupdate=func.now() only fires when a mapped
            # column goes dirty, and on the fail-open regen path build_working_context can return the
            # SAME prior string (working_context not dirty) — so a just-active thread would otherwise
            # keep a stale updated_at and sort as old in the threads-history sidebar. Appending
            # two Message rows IS activity; reflect it regardless of whether the scratchpad text changed.
            conv.updated_at = now
    except Exception as exc:  # noqa: BLE001 — conversational memory must NEVER break the answer
        log.warning("conversation turn persistence failed; answer unaffected (%s)", exc)


def _trace_view(r: Retrieval) -> "RetrievalTraceView | None":
    """The safe caller-facing subset of the internal trace: ordered stages
    + touched source ids + depth, PLUS the ACTUAL retrieved content — the ranked seed chunks and the
    traversed graph concepts, each brain-attributed. None when no trace was built (fail-open).

    Visibility-safe by construction: every chunk/concept/id comes from `r.trace`, which was built
    from the retrieval that retrieve() already scoped to the caller's authorized brains — so the
    view can only expose content the caller was authorized to retrieve (no cross-tenant leak)."""
    from stoa.retrieval.schemas import RetrievalTraceView
    t = r.trace
    if t is None:
        return None
    return RetrievalTraceView(stages=list(t.stages), seed_source_ids=list(t.seed_source_ids),
                              context_source_ids=list(t.context_source_ids),
                              graph_depth=t.graph_depth,
                              seed_chunks=list(t.seed_chunk_texts),
                              concepts=list(t.concepts),
                              models=(dict(t.models) if t.models else None))


def answer(*, session: Session, settings: Settings, llm: LLMProvider,
           brain_ids: list[uuid.UUID], question: str,
           file_back: bool = False, file_back_title: str = "",
           chat_model: str | None = None,
           public_origin: str = "", include_trace: bool = False,
           with_gap_note: bool = True,
           partitions: "list[RetrievalPartition] | None" = None,
           actor_id: uuid.UUID | None = None,
           raw_question: str | None = None,
           conversation_id: uuid.UUID | None = None) -> ChatAnswer:
    """Blocking hybrid retrieval + synthesis (unchanged contract, additive kwargs). Thin composition
    of the three units above so the CLI / JSON /ask / existing tests keep working identically.
    `chat_model` is an optional per-request CHAT override (wins for this call).

    `partitions` threads the retrieval partition seam through — None (OSS default) is the
    byte-identical single-session path; a federated deployment passes explicit partitions.

    Synthesis (the requester seam): the provider that GENERATES the answer is resolved via
    `_synthesis_llm` — default = today's brain_ids[0] scoping (byte-identical single-user),
    overridable so the REQUESTER pays for generation, separately from which brains are read.

    Conversation layer (additive; None everywhere = byte-identical single-turn path):
      • `question` is what RETRIEVAL + synthesis see — the caller passes the conversation-FRAMED
        question here when a conversation is active (frame_question wires prior state as
        reference-resolution-only). GROUNDING FIREWALL: framing shapes the QUESTION only and is never
        merged into the citable context block.
      • `raw_question` is the UN-framed user question. When set it is what the query Event logs, what
        file-back titles default to, AND what is persisted as the user Message — so the durable record
        is the real question, never the framing wrapper. None → defaults to `question` (byte-identical).
      • `conversation_id`, when set, persists this turn (user + assistant Message rows) and regenerates
        the conversation's bounded working-context, INSIDE the same tenant-scoped write step as
        record_answer. Fail-open (record_conversation_turn): a memory hiccup never breaks the answer.

    Provenance layer (all fail-open — never block the answer):
      • `public_origin` — when set, sources[] carry resolvable stoa_url deep-links (IDs-only).
      • `include_trace` — when True, ChatAnswer.trace carries the safe retrieval trace.
      • `with_gap_note` — when True (default), a confident-only gap-note may be attached.
    """
    raw = raw_question if raw_question is not None else question
    r = retrieve(session=session, settings=settings, llm=llm,
                 brain_ids=brain_ids, question=question, public_origin=public_origin,
                 partitions=partitions)
    chat_llm = _synthesis_llm(session, llm, brain_ids, chat_model)
    text = "".join(synthesize_stream(chat_llm, r)).strip()
    # Compute the gap-note FIRST, on the requester-armed session (its reads want the requester's scope,
    # and gap_note_for reads Claims/sources — NOT the not-yet-written Event/Page — so the value is
    # independent of whether the write ran first). Doing it before the write means the terminal write's
    # tenant_scope (below) has no follow-on read to pollute, which is exactly what let the OLD code
    # leave the blocking write un-armed. Fail-open: gap_note_for never raises (returns "").
    gap = ""
    if with_gap_note:
        from stoa.retrieval.provenance import gap_note_for
        gap = gap_note_for(session, brain_ids, r.sources)
    # Write-tenant seam, blocking path: arm the terminal write to the PRIMARY
    # brain's OWNER tenant, even when brain_ids[0] is a SHARED brain owned by ANOTHER tenant than
    # the requester the ambient session is armed to — mirroring the streaming path (chat.py
    # _ask_event_stream). tenant_scope's SET LOCAL persists to end-of-transaction, but that is now
    # HARMLESS: the gap-note (the only follow-on read) already ran, and nothing reads after this — the
    # request session commits/closes next. Default resolver None (OSS/self-host) → tenant_scope no-op →
    # byte-identical single-user (record_answer runs exactly as before).
    wt = resolve_write_tenant(session=session, brain_ids=brain_ids)
    with tenant_scope(session, wt):
        # Resolve WHOSE provider embeds the filed-back Page — the PRIMARY brain's OWNER, so a
        # shared-brain file-back embeds on (and bills) the owner's key, not the requester's synthesis
        # provider. Resolved INSIDE the armed write scope (a vault-backed build reads the owner's key
        # correctly). Default None resolver → chat_llm → byte-identical single-user. Gated on file_back
        # (record_answer only consumes embed_llm when file_back AND text) so a non-file-back write does
        # NOT trigger a needless owner-provider build (red-team: avoid a per-write vault round-trip and
        # any spurious keyless-owner raise on a read-only ask); embed_llm=None then is byte-identical.
        embed_llm = resolve_write_embed_llm(session, brain_ids, chat_llm) if file_back else None
        record_answer(session=session, brain_ids=brain_ids, question=raw, text=text,
                      file_back=file_back, file_back_title=file_back_title, llm=chat_llm,
                      actor_id=actor_id, embed_llm=embed_llm)
        # Persist the conversation turn + regenerate its scratchpad in the SAME tenant-scoped
        # write step (fail-open — never breaks the answer). No-op when no conversation is active.
        if conversation_id is not None and brain_ids:
            # Flush record_answer's OWN writes (query Event / file-back Page) to the outer txn FIRST,
            # so a record_answer WRITE failure (e.g. a file-back dup-title IntegrityError) surfaces on
            # the answer path with correct attribution — NOT swallowed + mislabeled by
            # record_conversation_turn's broad fail-open handler (which wraps only conversation work).
            session.flush()
            record_conversation_turn(session=session, conversation_id=conversation_id,
                                     brain_id=brain_ids[0], question=raw, answer_text=text,
                                     llm=chat_llm, actor_id=actor_id,
                                     # reopened-provenance: persist the assistant turn's sources
                                     # (the same deep-linkable provenance AnswerOut returns).
                                     sources=source_provenance_dicts(r.sources))
        session.flush()
    return ChatAnswer(text=text, citations=r.citations, embedder_note=r.embedder_note,
                      retrieval_note=r.retrieval_note, sources=r.sources,
                      trace=_trace_view(r) if include_trace else None, gap_note=gap)
