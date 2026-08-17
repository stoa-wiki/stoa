import math
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from stoa.config import Settings
from stoa.ingest.progress import NULL_REPORTER, ProgressReporter
from stoa.ingest.resolve import node_vector_candidates
from stoa.ingest.schemas import (
    ExtractionResult, WritePlan, ReconciledNode, NodeCandidate, PlannedClaim, PlannedEdge,
)
from stoa.ingest.valid_time import resolve_validity
from stoa.models import Brain, Node, Claim
from stoa.providers.embedder import BrainEmbedder
from stoa.providers.llm import LLMProvider

_CONTRADICTION_PROMPT = """Two claims about the same entity. Do they contradict each other?
Answer with exactly one word: CONTRADICTS or CONSISTENT.

Existing: {old}
New: {new}"""


def _cosine_distance(a: list[float], b: list[float]) -> float:
    """Cosine distance in [0, 2] (pgvector convention: 0 = identical, 1 = orthogonal, 2 = opposite),
    so the G2 contradiction pre-filter's threshold reads consistently with Node.embedding.cosine_distance
    and the rest of config. FAIL-SAFE by design (the correctness-first guardrail): a degenerate input
    (empty / mismatched dims / zero vector) returns 0.0 → treated as 'maximally similar' → the pair is
    KEPT for the LLM contradiction check, never silently dropped."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if not na or not nb:
        return 0.0
    return 1.0 - dot / (na * nb)


def _match_name_or_alias(session: Session, brain_id: uuid.UUID, name: str) -> Node | None:
    """Deterministic entity resolution: case-insensitive exact match on the node name OR on a
    learned alias (aliases are stored lowercased; matched via JSONB containment so the GIN
    index on nodes.aliases is usable). Exact/alias hits short-circuit fuzzy vector matching."""
    stmt = (
        select(Node)
        .where(Node.brain_id == brain_id)
        .where(
            (func.lower(Node.name) == name.lower())
            | (Node.aliases.contains([name.lower()]))
        )
    )
    return session.execute(stmt).scalars().first()


def _candidates_and_suggestion(
    session: Session, brain_id: uuid.UUID, vec: list[float], settings: Settings,
) -> tuple[list[NodeCandidate], uuid.UUID | None]:
    """The single home for the vector-candidate + auto-accept policy shared by analyze-time
    reconcile (_attach_candidates) and the live-preview re-resolve (pipeline.refresh_preview):
    fetch vector-similar existing nodes for `vec`, and pre-suggest the top one iff it's within the
    auto-accept distance. Kept in one place so the auto-accept threshold can't drift between the two
    call sites."""
    candidates = node_vector_candidates(
        session, brain_id, vec,
        k=settings.resolution_candidate_k,
        max_distance=settings.resolution_suggest_distance,
    )
    suggested = (
        candidates[0].node_id
        if candidates and candidates[0].score <= settings.resolution_autoaccept_distance
        else None)
    return candidates, suggested


def _attach_candidates(session: Session, brain_id: uuid.UUID, llm: LLMProvider,
                       settings: Settings, node: ReconciledNode) -> None:
    """Embed the extracted entity on demand and attach vector-similar existing nodes as merge
    candidates. The top candidate is pre-suggested only if within the auto-accept distance.
    Never sets existing_id (that stays an exact/alias-only signal)."""
    brain = session.get(Brain, brain_id)
    query_vec = BrainEmbedder(llm, brain).embed((node.name + " " + node.summary).strip())
    if query_vec is None:
        return  # empty entity text → no vector candidates
    # Part A: freeze the analyze-time vector on the node so commit's re-resolve + the live
    # preview reuse it (pure pgvector, no model call). It was already computed here for candidates and
    # otherwise discarded; a stored-then-reused vector is byte-identical to a recompute (deterministic).
    node.embedding = query_vec
    node.candidates, node.suggested_existing_id = _candidates_and_suggestion(
        session, brain_id, query_vec, settings)


def reconcile(session: Session, brain_id: uuid.UUID,
              extraction: ExtractionResult, llm: LLMProvider, *,
              settings: Settings,
              compute_candidates: bool = False,
              reporter: ProgressReporter = NULL_REPORTER) -> WritePlan:
    """Stage 6: resolve extracted facts against the existing brain into a WritePlan.

    Resolution is exact name/alias match first. When `compute_candidates` is set (review mode),
    an entity with no exact/alias hit also gets vector-similarity merge candidates attached for
    human review — never an automatic merge (existing_id is only ever set by an exact/alias hit).
    In auto-ingest mode (`compute_candidates=False`) no fuzzy work runs at all.
    """
    # Collect all entity names (from entities + relationship endpoints + claim subjects).
    # Dedup is case-insensitive (matching the DB lookup), keyed by lowercased name, while
    # the ReconciledNode preserves the first-seen original-cased display name.
    names: dict[str, ReconciledNode] = {}

    def ensure(name: str, type_: str = "entity", summary: str = "") -> None:
        key = name.lower()
        if key in names:
            if summary and not names[key].summary:
                names[key].summary = summary
            return
        existing = _match_name_or_alias(session, brain_id, name)
        node = ReconciledNode(
            name=name, type=type_, summary=summary,
            existing_id=existing.id if existing else None,
        )
        if existing is None and compute_candidates:
            _attach_candidates(session, brain_id, llm, settings, node)
        names[key] = node

    def canon(n: str) -> str:
        """Resolve a name to its canonical original-cased display name (== some node.name)."""
        return names[n.lower()].name

    for e in extraction.entities:
        ensure(e.name, e.type, e.summary)
    for r in extraction.relationships:
        ensure(r.source); ensure(r.target)
    for c in extraction.claims:
        ensure(c.entity)

    edges = [PlannedEdge(source_name=canon(r.source), target_name=canon(r.target),
                         relation=r.relation)
             for r in extraction.relationships]

    # G2 contradiction pre-filter (efficiency). The LLM contradiction check below is O(N*M) generation
    # calls (N new claims x M active claims on the resolved node). When on, embed the claim texts and
    # SKIP the expensive LLM call for existing claims that are clearly unrelated to the new one (cosine
    # distance beyond the ceiling) — so the LLM runs only on plausibly-same-fact pairs. Claims carry no
    # stored embedding, so we embed the text on the fly through the brain's pinned embedder; existing-
    # claim vectors are cached across new claims within THIS call. High-recall / fail-safe: on any doubt
    # (empty text → None vector, degenerate distance) the pair is KEPT (see _cosine_distance). Off falls
    # back to the exhaustive check. Setup is skipped entirely when off (no brain fetch / no embedder).
    prefilter = settings.reconcile_contradiction_prefilter
    _brain = session.get(Brain, brain_id) if prefilter else None
    embedder = BrainEmbedder(llm, _brain) if prefilter else None
    # Per-embedder auto-calibration: use the brain's calibrated contradiction ceiling when present, else
    # the global Settings default (NULL-safe → byte-identical for existing brains + the default Titan
    # user). Cosine geometry is per-embedder, so a fixed 0.80 would mean the wrong thing on another
    # embedder. Only consulted when the pre-filter is ON (else this ceiling is unused).
    from stoa.calibration import resolve_brain_thresholds
    max_distance = resolve_brain_thresholds(_brain, settings)[2]
    existing_vecs: dict[uuid.UUID, list[float] | None] = {}   # cache: claim id -> its text embedding

    planned_claims: list[PlannedClaim] = []
    total_claims = len(extraction.claims)
    for idx, c in enumerate(extraction.claims, 1):
        reporter.step(idx, total_claims,
                      f"checking claim {idx}/{total_claims} for contradictions · via {llm.inference_model_id}")
        contradicts_id: uuid.UUID | None = None
        node = names[c.entity.lower()]
        if node.existing_id is not None:
            existing_claims = session.execute(
                select(Claim).where(Claim.node_id == node.existing_id)
                             .where(Claim.status == "active")
            ).scalars().all()
            # Embed the new claim once (only if there is something to compare it against).
            new_vec = embedder.embed(c.text) if (prefilter and existing_claims) else None
            for ec in existing_claims:
                if prefilter and new_vec is not None:
                    if ec.id not in existing_vecs:
                        existing_vecs[ec.id] = embedder.embed(ec.text)
                    ec_vec = existing_vecs[ec.id]
                    # Skip the LLM only when BOTH embeddings exist and they are clearly unrelated;
                    # a missing embedding falls through to the LLM (never silently drop a contradiction).
                    if ec_vec is not None and _cosine_distance(new_vec, ec_vec) > max_distance:
                        continue
                verdict = llm.complete(_CONTRADICTION_PROMPT.format(old=ec.text, new=c.text))
                if "CONTRADICTS" in verdict.upper():
                    contradicts_id = ec.id
                    break
        # Resolve the extractor's EXPLICIT-ONLY validity strings into stored
        # (valid_from, valid_to, valid_precision) here (the O2 guard's deterministic second line — a
        # relative/vague date parses to None, never a fabricated date), and thread them onto the
        # PlannedClaim. This is pure DETECTION-adjacent threading: it does NOT change contradicts_id
        # (the LLM verdict is unchanged), so the existing reconcile suite stays green. The valid-time
        # CONSEQUENCE (coexist/truncate/supersede) is applied later, at the commit supersede path.
        vf, vt, vp = resolve_validity(c.valid_from, c.valid_to, c.valid_precision)
        planned_claims.append(PlannedClaim(entity_name=canon(c.entity), text=c.text,
                                           contradicts_existing_id=contradicts_id,
                                           source_quote=c.quote,
                                           valid_from=vf, valid_to=vt, valid_precision=vp))

    return WritePlan(nodes=list(names.values()), edges=edges, claims=planned_claims)
