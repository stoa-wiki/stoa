"""The self-building type/relation vocabulary: canonicalization CORE.

A REVERSIBLE MAPPING LAYER over retained raw labels. This module owns:

  * normalize(label)                — deterministic fold (case, trim, snake/camel→space, singular↔plural).
  * seed_entity_types(...)          — the domain-agnostic seed set for a brand-new brain.
  * canonicalize_entity_type(...)   — map a raw label → a canonical entity_type id (the F2 entry point).
  * canonicalize_relation_type(...) — same shape, carrying domain/range endpoint fields (populated by F2).
  * resolve_type(...)               — follow the merged_into_id alias chain to the survivor.
  * apply_type_merge(...) / unmerge(...) — a REVERSIBLE, lossless alias-FK merge.

Merges are FLAT — chains are FORBIDDEN: apply_type_merge refuses to merge a loser that is
itself a merge winner, or an already-merged loser. The common "many→one" consolidation still works
(merge every loser INTO the final survivor, never through an intermediate). Reversibility is
INSTANCE-LOCAL: the `type_merge` ledger is NOT carried in the bundle, so `unmerge` does not survive a
bundle round-trip — only the consolidated result travels (merged_into_id + the node/edge FKs).

The VERY-conservative auto-merge posture:
  * The ONLY thing that auto-aliases is a TRIVIAL NORMALIZATION TWIN (step 1) — Person/person/PERSON,
    works_at/worksAt. Everything else is either accepted as a brand-new type or merely *suggested*.
  * A genuinely NOVEL label (low embedding match) → a new `proposed` type, ACCEPTED automatically (adding
    a type is safe — it's today's behaviour, now remembered; no human approval needed to ADD).
  * A semantic look-alike — its NEAREST stable type at/above the embedder-calibrated SUGGEST_SIM floor,
    including a purely-semantic HIGH match — → a new `proposed` type PLUS a proposed-merge SUGGESTION for
    optional human review. NEVER auto-merged.
So the only human touch is the rare semantic-merge suggestion; a self-hoster can ignore it forever.
"""
from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.events import _lock_brain
from stoa.models import Node
from stoa.vocab_models import (
    STATUS_APPROVED,
    STATUS_MERGED,
    STATUS_PROPOSED,
    STATUS_SEED,
    EntityType,
    RelationType,
    TypeMerge,
    TypeMergeSuggestion,
)

# Cosine-similarity bands. The posture is still "don't merge unless you're extremely sure it's
# a trivial format twin" — the ONLY auto-merge is a deterministic normalization twin (step 1) or a HIGH
# match that is ALSO a twin (belt-and-suspenders); everything semantic is merely *suggested*.
#
# SUGGEST_SIM is the floor for QUEUING an optional merge SUGGESTION toward the nearest stable (seed/
# approved) type. RECALIBRATED for the DEFAULT OSS embedder (Bedrock Titan v2) — see the real-Titan
# grounding in Settings.vocab_merge_suggest_min_similarity. On Titan a genuine seed synonym embeds LOW
# (company→Organization 0.253, individual→Person 0.461; band 0.135–0.461), so the old 0.80 band never
# fired (F merge-suggestion recall was 0.0). 0.18 catches ~11/12 true synonyms while leaving genuinely-
# novel labels (nearest-seed sim ~0.13) as accepted `proposed` types — the recurrence floor is the second
# anti-flood line. EMBEDDER-DEPENDENT (cosine scale is per-embedder); a caller (the ingest pipeline)
# threads Settings.vocab_merge_suggest_min_similarity so an operator on a different embedder can retune it.
HIGH_SIM = 0.92
SUGGEST_SIM = 0.18


# ── the domain-agnostic seed set — universal, schema.org-aligned anchors, NOT a domain schema ────
# (label, definition, schema.org type). Seeds carry NO aliases: only true normalization twins ever
# auto-alias, so semantic synonyms (company→organization, individual→person) are only ever *suggested*
# (this is what keeps "individual ⊃ person must NOT auto-merge" green). The escape hatch (proposed
# types) does the real domain work, so a legal/medical/cooking/code brain all behave identically.
_SEED_ENTITY_TYPES: list[tuple[str, str, str]] = [
    ("Person", "An individual human being.", "Person"),
    ("Organization", "A company, institution, agency, team, or other group of people.", "Organization"),
    ("Location", "A physical place or geographic area.", "Place"),
    ("Event", "Something that happens at a particular time and place.", "Event"),
    ("Concept", "An abstract idea, theory, method, or principle.", "Thing"),
    ("Document", "A written or recorded work: a file, report, article, or record.", "CreativeWork"),
    ("Product", "A good or service that is offered or produced.", "Product"),
    ("Topic", "A subject of discussion or interest.", "Thing"),
    ("Task", "A unit of work, an action item, or an activity.", "Action"),
    ("DateTime", "A date, time, or temporal reference.", "DateTime"),
    ("Thing", "A generic entity that does not fit any more specific type (the fallback).", "Thing"),
]


@dataclass
class CanonResult:
    """The outcome of canonicalizing one raw label. `type_id` is the canonical vocabulary id F2 stamps on
    the node/edge (the primary contract). `action` records WHICH path fired — for tests + F3:
      * "aliased"         — folded onto an existing type (a normalization twin, or a repeat of a proposed
                            type). usage_count was incremented. The ONLY auto-merge.
      * "created"         — a genuinely novel type; accepted as `proposed`. No suggestion.
      * "merge_suggested" — a new `proposed` type was created AND a TypeMergeSuggestion was queued for
                            optional human review (`suggestion_id`). NEVER auto-merged.
    """
    type_id: uuid.UUID
    action: str
    suggestion_id: uuid.UUID | None = None


# ── normalize ─────────────────────────────────────────────────────────────────────────────────────
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_NONWORD_RE = re.compile(r"[\s_\-/]+")


def _singularize(word: str) -> str:
    """A light, deterministic singularizer for the trivial-twin fold. Symmetric (applied to both sides
    of every comparison), so it can only ever collapse forms that normalize identically — never invents a
    cross-word collision that matters, because a merge requires the WHOLE normalized string to match."""
    if len(word) <= 3:
        return word
    if word.endswith("ies"):
        return word[:-3] + "y"                       # companies → company
    if word.endswith(("ses", "xes", "zes", "ches", "shes")):
        return word[:-2]                             # boxes → box, classes → class
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]                             # persons → person, organizations → organization
    return word


def normalize(label: str) -> str:
    """Fold a raw type/relation label to its canonical comparison form: lowercase, trim, snake/camel and
    hyphen/slash → single spaces, and a light per-token singularize. Person/person/PERSON/persons →
    'person'; works_at/worksAt/'works at' → 'work at'. Genuinely distinct concepts (author/editor,
    individual/person) do NOT collapse — those are for the embedding step, never a deterministic twin.

    Robust to a non-str input (finding B/F2): a stray non-str alias element (JSONB carries whatever was
    stored/imported) coerces to '' rather than crashing a future canonicalize."""
    s = _CAMEL_RE.sub(" ", label if isinstance(label, str) else "").strip()
    s = _NONWORD_RE.sub(" ", s).lower().strip()
    if not s:
        return ""
    return " ".join(_singularize(tok) for tok in s.split(" "))


def _normalization_equivalent(a: str, b: str) -> bool:
    return normalize(a) == normalize(b)


# ── embedding candidate query (mirrors ingest.resolve.node_vector_candidates, over the vocab table) ──
def _type_vector_candidates(session: Session, model, brain_id: uuid.UUID, query_vec: list[float],
                            *, k: int, statuses: tuple[str, ...]):
    """Nearest vocab entries to query_vec within brain_id (cosine, closest first), restricted to `statuses`
    and rows that HAVE an embedding. Returns (row, similarity) pairs. Reuses the pgvector cosine primitive
    the same way resolve.node_vector_candidates does."""
    dist = model.embedding.cosine_distance(query_vec)
    stmt = (
        select(model, dist.label("dist"))
        .where(model.brain_id == brain_id)
        .where(model.embedding.isnot(None))
        .where(model.status.in_(statuses))
        .order_by(dist)
        .limit(k)
    )
    out = []
    for row, distance in session.execute(stmt):
        if distance is None:
            continue
        out.append((row, 1.0 - float(distance)))     # cosine similarity = 1 - cosine distance
    return out


def _coerce_embedding(embedding_or_text, embed_fn) -> list[float] | None:
    """`embedding_or_text` is either a pre-computed vector (list[float]) or a str to embed via `embed_fn`
    (F2 passes the already-computed label+definition vector; a caller may pass text + an embedder)."""
    if embedding_or_text is None:
        return None
    if isinstance(embedding_or_text, str):
        if embed_fn is None:
            return None
        try:
            return embed_fn(embedding_or_text)
        except Exception:
            return None
    return list(embedding_or_text)


# ── the generic canonicalization core (shared by entity + relation) ─────────────────────────────────
def _canonicalize(session: Session, model, brain_id: uuid.UUID, raw_label: str, *,
                  kind: str, embedding: list[float] | None, definition: str,
                  high_sim: float, suggest_sim: float, tenant_id: uuid.UUID | None,
                  extra: dict | None = None) -> CanonResult:
    norm = normalize(raw_label)

    # Step 1 — deterministic exact/alias match (the ONLY auto-merge). Compare against every LIVE
    # (non-merged) entry's normalized canonical_label and its learned normalized aliases.
    live = list(session.execute(
        select(model).where(model.brain_id == brain_id).where(model.status != STATUS_MERGED)
    ).scalars())
    for t in live:
        # Finding B/F2: skip non-str alias elements (defense-in-depth; import hardening also clears imported aliases).
        alias_norms = {normalize(a) for a in (t.aliases or []) if isinstance(a, str)}
        if norm and (norm == normalize(t.canonical_label) or norm in alias_norms):
            t.usage_count = (t.usage_count or 0) + 1
            session.flush()
            return CanonResult(type_id=t.id, action="aliased")

    # Step 2 — embedding match against the STABLE vocab (seed + approved) only.
    def _create(status: str) -> model:
        row = model(brain_id=brain_id, tenant_id=tenant_id, canonical_label=raw_label,
                    definition=definition or "", status=status, usage_count=1,
                    embedding=embedding, aliases=[], **(extra or {}))
        session.add(row)
        session.flush()
        return row

    def _suggest(new_row, target_row, sim: float) -> uuid.UUID:
        s = TypeMergeSuggestion(brain_id=brain_id, tenant_id=tenant_id, kind=kind,
                                source_type_id=new_row.id, target_type_id=target_row.id,
                                similarity=float(sim), status="pending")
        session.add(s)
        session.flush()
        return s.id

    if embedding is not None:
        cands = _type_vector_candidates(session, model, brain_id, embedding, k=1,
                                        statuses=(STATUS_SEED, STATUS_APPROVED))
        if cands:
            top, sim = cands[0]
            if sim >= high_sim and _normalization_equivalent(raw_label, top.canonical_label):
                # Belt-and-suspenders: a HIGH match that is ALSO a normalization twin (rare — step 1
                # usually catches it). Safe to auto-alias; remember the raw form as a learned alias.
                top.usage_count = (top.usage_count or 0) + 1
                aliases = list(top.aliases or [])
                if norm not in {normalize(a) for a in aliases if isinstance(a, str)}:
                    aliases.append(raw_label)
                    top.aliases = aliases
                session.flush()
                return CanonResult(type_id=top.id, action="aliased")
            if sim >= suggest_sim:
                # The NEAREST stable type is at/above the (embedder-calibrated) suggestion floor —
                # HIGH-but-purely-semantic, or a lower Titan-band synonym → NEW proposed type + a review
                # SUGGESTION toward that nearest anchor. Very conservative: a semantic resemblance is
                # never enough to auto-merge, and the target is always a seed/approved anchor (so two
                # distinct co-hyponym proposed types are never suggested to merge with each other).
                new = _create(STATUS_PROPOSED)
                sug = _suggest(new, top, sim)
                return CanonResult(type_id=new.id, action="merge_suggested", suggestion_id=sug)

    # Genuinely novel (no vector, no candidates, or below the suggestion floor) → accept a new proposed type.
    new = _create(STATUS_PROPOSED)
    return CanonResult(type_id=new.id, action="created")


def canonicalize_entity_type(session: Session, brain_id: uuid.UUID, raw_label: str, *,
                             embedding_or_text: "list[float] | str | None" = None,
                             embed_fn: "Callable[[str], list[float] | None] | None" = None,
                             definition: str = "", high_sim: float = HIGH_SIM,
                             suggest_sim: float = SUGGEST_SIM,
                             tenant_id: uuid.UUID | None = None) -> CanonResult:
    """Map a raw entity-type label → a canonical `entity_type` id (the F2 ingest entry point). See the
    module docstring for the very-conservative posture. `embedding_or_text` is either a pre-computed
    vector or text to embed via `embed_fn` (F2 passes the label+definition vector it already computed).
    `suggest_sim` is the embedder-calibrated merge-suggestion floor (default Titan-tuned SUGGEST_SIM; the
    ingest pipeline threads Settings.vocab_merge_suggest_min_similarity so a different embedder retunes)."""
    embedding = _coerce_embedding(embedding_or_text, embed_fn)
    return _canonicalize(session, EntityType, brain_id, raw_label, kind="entity",
                         embedding=embedding, definition=definition, high_sim=high_sim,
                         suggest_sim=suggest_sim, tenant_id=tenant_id)


def canonicalize_relation_type(session: Session, brain_id: uuid.UUID, raw_label: str, *,
                               embedding_or_text: "list[float] | str | None" = None,
                               embed_fn: "Callable[[str], list[float] | None] | None" = None,
                               definition: str = "", high_sim: float = HIGH_SIM,
                               suggest_sim: float = SUGGEST_SIM,
                               domain_type_ids: "list[uuid.UUID] | None" = None,
                               range_type_ids: "list[uuid.UUID] | None" = None,
                               tenant_id: uuid.UUID | None = None) -> CanonResult:
    """Map a raw relation label → a canonical `relation_type` id. SAME shape as entity canonicalization,
    plus the typical endpoint types (`domain_type_ids`/`range_type_ids`) — the disambiguation signal F2
    uses (types are canonicalized FIRST, then relations). Present now; F2 populates them from the actual
    endpoints. Direction handling (employed_by/employs) also rides on F2's endpoint signal."""
    embedding = _coerce_embedding(embedding_or_text, embed_fn)
    extra = {"domain_type_ids": list(domain_type_ids) if domain_type_ids else None,
             "range_type_ids": list(range_type_ids) if range_type_ids else None}
    return _canonicalize(session, RelationType, brain_id, raw_label, kind="relation",
                         embedding=embedding, definition=definition, high_sim=high_sim,
                         suggest_sim=suggest_sim, tenant_id=tenant_id, extra=extra)


# ── alias-chain resolution ──────────────────────────────────────────────────────────────────────────
def resolve_type(session: Session, type_id: uuid.UUID, *, model=EntityType) -> uuid.UUID:
    """Follow the merged_into_id alias chain to the surviving canonical id. Cycle-guarded (a forged/looped
    chain returns the last id seen rather than spinning)."""
    seen: set[uuid.UUID] = set()
    cur = session.get(model, type_id)
    if cur is None:
        return type_id
    while cur.merged_into_id is not None and cur.id not in seen:
        seen.add(cur.id)
        nxt = session.get(model, cur.merged_into_id)
        if nxt is None:
            break
        cur = nxt
    return cur.id


# ── reversible, lossless merge / unmerge ──────────────────────────────────────────────────────
def is_merge_winner(session: Session, type_id: uuid.UUID, *, model=EntityType) -> bool:
    """True when some row in `type_id`'s brain is aliased INTO it (`merged_into_id == type_id`) — i.e.
    `type_id` is the WINNER of an active merge. A further merge of such a row would create a CHAIN, which
    `apply_type_merge` forbids (merges are FLAT). The F3 maintenance handler pre-checks this
    to gracefully no-op on a stale finding rather than surfacing the refusal as a 500."""
    row = session.get(model, type_id)
    if row is None:
        return False
    return session.execute(
        select(model.id).where(model.brain_id == row.brain_id)
        .where(model.merged_into_id == type_id).limit(1)).first() is not None


def apply_type_merge(session: Session, loser_id: uuid.UUID, winner_id: uuid.UUID, *,
                     reason: str = "") -> TypeMerge:
    """Alias `loser` INTO `winner`: set loser.merged_into_id → the winner's SURVIVOR, mark it 'merged',
    re-point every node whose canonical_type_id == loser to the survivor, and move loser.usage_count onto
    the survivor. Records a TypeMerge ledger row capturing EXACTLY what changed so `unmerge` restores
    losslessly. The raw `node.type` is NEVER touched (that is the whole reversible-mapping-layer point).

    Merges are FLAT — chains are FORBIDDEN. `remapped_ids` is a stale snapshot, so a chained
    merge (A→B then B→C) plus a non-LIFO `unmerge` would silently corrupt `node.canonical_type_id`;
    forbidding chains is the simplest robust invariant, and the common "many→one" consolidation still
    works (merge every loser INTO the final survivor, never through an intermediate). Refuses:
      * a no-op / cross-brain / self-cycle merge (winner must not resolve back to loser);
      * an ALREADY-MERGED loser (no double-merge — the stale-ledger corruption vector);
      * a loser that is itself a merge WINNER (that would create a chain).
    NOTE on reversibility scope: the `type_merge` ledger is INSTANCE-LOCAL — it is NOT exported in the
    bundle, so `unmerge` does not survive a bundle round-trip (only the consolidated result travels via
    `merged_into_id` + the node/edge FKs). See stoa.bundle for the documented carry decision.

    Concurrency (finding A4 — LOCK-FIRST-THEN-FRESH-READ, mirrors stoa.events.record_event): the whole
    decision-and-write (the already-merged / is-winner / cross-brain / cycle refusals AND the
    `remapped_ids` capture + `usage_count` read-modify-write) must evaluate COMMITTED state under the
    per-brain advisory lock. So we take the lock FIRST, then RE-READ the participants fresh under it — a
    minimal pre-lock read only resolves the loser's brain id so we lock the RIGHT brain. A second
    concurrent same-brain merge therefore BLOCKS on the lock, re-reads, observes the loser is already
    merged, and REFUSES (no second `applied` ledger row, no double-moved usage_count). Locking AFTER the
    reads (the earlier shape) was the bug: the second merge decided on its stale pre-lock snapshot and
    double-merged. The partial UNIQUE index on `type_merge (loser_id) WHERE status='applied'` (migration
    0035) is the belt-and-suspenders DB backstop for the no-advisory-lock case (non-Postgres / a future
    bug). No-op lock on a non-Postgres backend; assumes READ COMMITTED (Postgres' default, and stoa's) —
    a stricter isolation level is never raised for these writes."""
    # Minimal PRE-lock read: only to resolve the loser's brain (existence + brain_id) so we lock the
    # right brain. Every field the decision depends on is re-read FRESH under the lock below.
    loser = session.get(EntityType, loser_id)
    winner = session.get(EntityType, winner_id)
    if loser is None or winner is None:
        raise ValueError("apply_type_merge: loser and winner must both exist")
    if loser.brain_id != winner.brain_id:
        raise ValueError("apply_type_merge: cannot merge across brains")
    # Finding A4: take the per-brain advisory lock FIRST, THEN re-read the decision state fresh under it,
    # so concurrent same-brain merges can't lost-update / double-merge on a stale pre-lock snapshot.
    _lock_brain(session, loser.brain_id)
    # Re-read the participants FRESH under the lock (expire the possibly-stale pre-lock snapshot; the
    # next attribute access re-SELECTs the committed row — the prior holder's commit is visible under
    # READ COMMITTED). The refusal checks + the usage_count RMW below now see committed state.
    session.expire(loser)
    session.expire(winner)
    loser = session.get(EntityType, loser_id)
    winner = session.get(EntityType, winner_id)
    if loser is None or winner is None:
        raise ValueError("apply_type_merge: loser and winner must both exist")
    if loser.brain_id != winner.brain_id:
        raise ValueError("apply_type_merge: cannot merge across brains")
    # Reversibility (closes findings A1/A2/A3): merges are FLAT.
    # (a) refuse an already-merged loser — a double-merge is the stale-snapshot corruption vector.
    if loser.merged_into_id is not None or loser.status == STATUS_MERGED:
        raise ValueError("apply_type_merge: refusing to re-merge an already-merged loser")
    # (b) refuse when the loser is itself a merge WINNER (some live row is aliased INTO it) — that chains.
    if is_merge_winner(session, loser_id):
        raise ValueError(
            "apply_type_merge: refusing a chained merge (the loser is itself a merge winner)")
    survivor_id = resolve_type(session, winner_id)   # collapse winner's own chain first
    if survivor_id == loser_id:
        raise ValueError("apply_type_merge: refusing a self/cycle merge")
    survivor = session.get(EntityType, survivor_id)

    remapped = [str(nid) for nid in session.execute(
        select(Node.id).where(Node.brain_id == loser.brain_id)
        .where(Node.canonical_type_id == loser_id)).scalars()]
    for nid in remapped:
        session.get(Node, uuid.UUID(nid)).canonical_type_id = survivor_id

    moved = loser.usage_count or 0
    survivor.usage_count = (survivor.usage_count or 0) + moved

    ledger = TypeMerge(brain_id=loser.brain_id, tenant_id=loser.tenant_id, kind="entity",
                       loser_id=loser_id, winner_id=survivor_id,
                       loser_prev_status=loser.status, usage_count_moved=moved,
                       remapped_ids=remapped, reason=reason, status="applied")
    session.add(ledger)

    loser.merged_into_id = survivor_id
    loser.status = STATUS_MERGED
    # Mark any pending suggestion between this pair as applied (best-effort provenance).
    for s in session.execute(
        select(TypeMergeSuggestion).where(TypeMergeSuggestion.brain_id == loser.brain_id)
        .where(TypeMergeSuggestion.source_type_id == loser_id)
        .where(TypeMergeSuggestion.status == "pending")).scalars():
        s.status = "applied"
    session.flush()
    return ledger


def unmerge(session: Session, loser_id: uuid.UUID) -> None:
    """Fully reverse the most recent applied merge of `loser`: re-point exactly the recorded node ids back
    to the loser, restore its prior status + merged_into_id, subtract the moved usage_count off the winner,
    and mark the ledger row 'reversed'. Lossless — only the ledger's recorded ids are touched, so the
    winner's OWN nodes are never disturbed."""
    ledger = session.execute(
        select(TypeMerge).where(TypeMerge.loser_id == loser_id)
        .where(TypeMerge.status == "applied")
        .order_by(TypeMerge.created_at.desc())).scalars().first()
    if ledger is None:
        raise ValueError("unmerge: no applied merge found for this type")
    loser = session.get(EntityType, loser_id)
    winner = session.get(EntityType, ledger.winner_id)

    for nid in (ledger.remapped_ids or []):
        node = session.get(Node, uuid.UUID(nid))
        if node is not None:
            node.canonical_type_id = loser_id

    if winner is not None:
        winner.usage_count = max(0, (winner.usage_count or 0) - (ledger.usage_count_moved or 0))
    if loser is not None:
        loser.merged_into_id = None
        loser.status = ledger.loser_prev_status or STATUS_PROPOSED

    for s in session.execute(
        select(TypeMergeSuggestion).where(TypeMergeSuggestion.source_type_id == loser_id)
        .where(TypeMergeSuggestion.status == "applied")).scalars():
        s.status = "pending"

    ledger.status = "reversed"
    ledger.reversed_at = datetime.now(timezone.utc)
    session.flush()


# ── ingest soft-prior shortlist ──────────────────────────────────────────────────────────────
def entity_type_shortlist(session: Session, brain_id: uuid.UUID, *,
                          query_embedding: "list[float] | None" = None,
                          top_n: int = 20, near_k: int = 10, max_size: int = 30) -> list[str]:
    """The soft-prior candidate shortlist F2 injects into the next ingest EXTRACT: the brain's
    most-used STABLE entity-type labels PLUS the stable types whose embedding is nearest the doc/chunk
    embedding (pgvector). It is reuse-pressure WITHOUT a hard enum — the extractor may still emit a novel
    free-text type (the escape hatch), so a genuinely new concept is captured, never force-fit. Only
    `seed`+`approved` feed the prior (a `proposed` auto-accepted-new or a `merged` alias is NEVER
    suggested for reuse). Bounded by `max_size` so the prompt can't bloat as the vocab grows.
    Returns canonical labels: usage-ranked first, then the nearest-by-embedding, deduped case-insensitively."""
    labels: list[str] = []
    seen: set[str] = set()

    def _add(lbl: str | None) -> None:
        if lbl and lbl.lower() not in seen:
            seen.add(lbl.lower())
            labels.append(lbl)

    if top_n > 0:
        for lbl in session.execute(
            select(EntityType.canonical_label)
            .where(EntityType.brain_id == brain_id)
            .where(EntityType.status.in_((STATUS_SEED, STATUS_APPROVED)))
            .order_by(EntityType.usage_count.desc(), EntityType.canonical_label)
            .limit(top_n)
        ).scalars():
            _add(lbl)

    if query_embedding is not None and near_k > 0:
        for row, _sim in _type_vector_candidates(session, EntityType, brain_id, query_embedding,
                                                  k=near_k, statuses=(STATUS_SEED, STATUS_APPROVED)):
            _add(row.canonical_label)

    return labels[:max_size]


# ── reads: resolve a brain's canonical type labels through the alias chain (reads-through-alias) ──
def brain_type_label_map(session: Session, brain_id: uuid.UUID, *, model=EntityType) -> dict:
    """Map every one of a brain's type ids → its SURVIVING canonical label (follow the merged_into_id
    alias chain). Loads the brain's vocab ONCE and resolves in-memory (no per-id session.get), so the
    read endpoints can surface the canonical type of a node — a merged type's nodes appear under the
    survivor and filtering-by-type stays consistent. Cycle-guarded like resolve_type()."""
    rows = list(session.execute(select(model).where(model.brain_id == brain_id)).scalars())
    by_id = {r.id: r for r in rows}
    out: dict = {}
    for r in rows:
        seen: set = set()
        cur = r
        while cur.merged_into_id is not None and cur.id not in seen:
            seen.add(cur.id)
            nxt = by_id.get(cur.merged_into_id)
            if nxt is None:
                break
            cur = nxt
        out[r.id] = cur.canonical_label
    return out


# ── seed ────────────────────────────────────────────────────────────────────────────────────────
def seed_entity_types(session: Session, brain, *,
                      embed_fn: "Callable[[str], list[float] | None] | None" = None,
                      tenant_id: uuid.UUID | None = None) -> list[EntityType]:
    """Seed a brand-new brain with the ~11 universal, schema.org-aligned entity types. Each is
    `status='seed'` with an embedding (best-effort via `embed_fn` over 'label: definition'; None on failure
    so brain creation never breaks — a type without an embedding still matches deterministically and
    backfills on re-embed). Domain-neutral by construction: no assumption about the user's data."""
    out: list[EntityType] = []
    for label, definition, schema_org in _SEED_ENTITY_TYPES:
        embedding = None
        if embed_fn is not None:
            try:
                embedding = embed_fn(f"{label}: {definition}")
            except Exception:
                embedding = None
        et = EntityType(brain_id=brain.id, tenant_id=tenant_id, canonical_label=label,
                        definition=definition, status=STATUS_SEED, usage_count=0,
                        embedding=embedding, aliases=[], schema_org_type=schema_org)
        session.add(et)
        out.append(et)
    session.flush()
    return out
