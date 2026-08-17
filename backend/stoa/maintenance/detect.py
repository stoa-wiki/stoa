import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from stoa.ingest.pages import slugify
from stoa.ingest.resolve import node_vector_candidates
from stoa.maintenance.schemas import Finding, LintReport
from stoa.models import Claim, Edge, Node, Page, PageLink
from stoa.vocab_models import (
    STATUS_MERGED, EntityType, RelationType, TypeMergeSuggestion,
)

# Pages that are structural, not entity/concept content — never flagged as orphans.
_STRUCTURAL_PAGES = {"index.md", "log.md", "overview.md"}


def _contradictions(session: Session, brain_id: uuid.UUID) -> list[Finding]:
    # A claim that contradicts another claim, where BOTH are still active.
    rows = session.execute(
        select(Claim).where(Claim.brain_id == brain_id)
        .where(Claim.status == "active").where(Claim.contradicts.isnot(None))
    ).scalars().all()
    out: list[Finding] = []
    for c in rows:
        old = session.get(Claim, c.contradicts)
        if old is not None and old.status == "active":
            out.append(Finding(kind="contradiction", target_id=str(c.id),
                               related_id=str(old.id),
                               subject=c.text, related_label=old.text,
                               detail=f"'{c.text}' contradicts still-active '{old.text}'"))
    return out


def _orphan_pages(session: Session, brain_id: uuid.UUID) -> list[Finding]:
    pages = session.execute(select(Page).where(Page.brain_id == brain_id)).scalars().all()
    # pages that are the TARGET of a resolved link (have inbound links)
    has_inbound = set(session.execute(
        select(PageLink.resolved_page_id).where(PageLink.brain_id == brain_id)
        .where(PageLink.resolved_page_id.isnot(None))
    ).scalars())
    # pages that are the SOURCE of any link (link out to something)
    has_outbound = set(session.execute(
        select(PageLink.src_page_id).where(PageLink.brain_id == brain_id)
    ).scalars())
    out: list[Finding] = []
    for p in pages:
        name = p.path.rsplit("/", 1)[-1]
        if name in _STRUCTURAL_PAGES:
            continue
        # Only a true orphan if it is neither linked-to NOR links-out — a page that
        # links out is a participating hub, not an orphan, even with no inbound links.
        if p.id not in has_inbound and p.id not in has_outbound:
            out.append(Finding(kind="orphan_page", target_id=str(p.id),
                               subject=p.path,
                               detail=f"{p.path} has no inbound or outbound links"))
    return out


def _dangling_links(session: Session, brain_id: uuid.UUID) -> list[Finding]:
    rows = session.execute(
        select(PageLink).where(PageLink.brain_id == brain_id)
        .where(PageLink.resolved_page_id.is_(None))
    ).scalars().all()
    return [Finding(kind="dangling_link", target_id=str(l.id),
                    subject=l.target_path,
                    detail=f"link to '{l.target_path}' resolves to no page") for l in rows]


def _duplicate_nodes(session: Session, brain_id: uuid.UUID) -> list[Finding]:
    nodes = session.execute(select(Node).where(Node.brain_id == brain_id)).scalars().all()
    by_name: dict[str, list] = {}
    for n in nodes:
        by_name.setdefault(n.name.lower(), []).append(n)
    out: list[Finding] = []
    for _, group in by_name.items():
        if len(group) > 1:
            survivor = group[0]
            for dup in group[1:]:
                out.append(Finding(kind="duplicate_node", target_id=str(dup.id),
                                   related_id=str(survivor.id),
                                   subject=dup.name, related_label=survivor.name,
                                   detail=f"'{dup.name}' duplicates '{survivor.name}'"))
    return out


def _vector_duplicate_nodes(session: Session, brain_id: uuid.UUID, *,
                            max_distance: float, k: int = 5) -> list[Finding]:
    """Near-duplicate entities the lowercased-exact-name check (_duplicate_nodes) can't see —
    e.g. a "Bob"/"Robert" pair that escaped ingest-time reconciliation. For every node WITH an
    embedding, ask the ingest pipeline's vector index for its nearest neighbours and flag those
    that are close (cosine distance <= max_distance) but NOT the node itself and NOT an
    exact-name match (those are already _duplicate_nodes' job — don't double-report).

    Emits kind="duplicate_node" so the existing human-gated merge path (resolve.merge_node)
    handles it unchanged. Reuses node_vector_candidates so ingest and lint agree on "similar".
    max_distance is a review-proposal threshold: keep it STRICT (high-confidence near-dups only),
    never an auto-merge — a human still approves every merge.

    SCALE: this issues one vector query per embedded node (O(N) round-trips; each is a
    cosine scan over the brain's node embeddings, as there's no ANN index on nodes.embedding
    today). That's milliseconds at the personal-KB target scale this runs at, and it's an
    on-demand op (never a per-request hot path) — but it degrades on a very large brain
    (thousands of embedded nodes). If brains grow big, collapse this to a single set-based
    self-join / LATERAL query and/or add a pgvector ivfflat/hnsw index on nodes.embedding.
    (The empty-brain guard in lint() skips this entirely when nothing is embedded.)
    """
    nodes = session.execute(select(Node).where(Node.brain_id == brain_id)).scalars().all()
    out: list[Finding] = []
    seen_pairs: set[frozenset[uuid.UUID]] = set()
    for n in nodes:
        if n.embedding is None:  # a node with no vector can't seed a similarity query
            continue
        candidates = node_vector_candidates(
            session, brain_id, list(n.embedding), k=k, max_distance=max_distance)
        for c in candidates:
            if c.node_id == n.id:                     # the node matches itself — skip
                continue
            if c.name.lower() == n.name.lower():      # exact-name dup -> _duplicate_nodes owns it
                continue
            pair = frozenset({n.id, c.node_id})
            if pair in seen_pairs:                    # symmetric pair {A,B} — emit once only
                continue
            seen_pairs.add(pair)
            # Deterministic survivor/dup by string uuid order, so re-running lint is idempotent:
            # survivor = lower str(uuid), dup = higher. Names follow the ids they belong to.
            names = {str(n.id): n.name, str(c.node_id): c.name}
            survivor_id, dup_id = sorted((str(n.id), str(c.node_id)))
            out.append(Finding(
                kind="duplicate_node", target_id=dup_id, related_id=survivor_id,
                subject=names[dup_id], related_label=names[survivor_id],
                detail=f"'{names[dup_id]}' may duplicate '{names[survivor_id]}' (vector-similar)"))
    return out


def _stale_claims(session: Session, brain_id: uuid.UUID, *,
                  max_age_days: int) -> list[Finding]:
    """Flag claims that warrant human review because they've aged or been superseded.

    Two honest, report-only signals (kind="stale_claim"), kept DISJOINT by status so a claim
    is flagged at most once (never double-emitted):
      1. AGED: an ACTIVE claim whose created_at is older than max_age_days — it may have gone
         stale without a refresh, so a human should confirm it still holds.
      2. SUPERSEDED-BUT-PRESENT: a claim with status="superseded" is retained (supersession
         history is intentionally kept), but a superseded claim still sitting in the graph is a
         review signal — flag it so a human can confirm it shouldn't surface in retrieval.

    Report-only by design (ACTION_BY_KIND["stale_claim"] == "none"): this NEVER auto-mutates or
    deletes a claim — it only surfaces candidates for human attention / future retrieval
    de-prioritization. Time uses timezone-aware UTC to match Claim.created_at (DateTime(tz=True)).
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    rows = session.execute(
        select(Claim).where(Claim.brain_id == brain_id)
    ).scalars().all()
    out: list[Finding] = []
    for c in rows:
        snippet = c.text if len(c.text) <= 80 else c.text[:77] + "..."
        if c.status == "superseded":
            # Disjoint from the aged signal (status-keyed); age-independent.
            out.append(Finding(kind="stale_claim", target_id=str(c.id), subject=snippet,
                               detail=f"claim superseded but still retained: '{snippet}'"))
        elif c.status == "active" and c.created_at is not None and c.created_at < cutoff:
            out.append(Finding(kind="stale_claim", target_id=str(c.id), subject=snippet,
                               detail=f"claim aged > {max_age_days}d without refresh: '{snippet}'"))
    return out


def _empty_entities(session: Session, brain_id: uuid.UUID) -> list[Finding]:
    """A Node with NO claims AND NO edges — a name that was extracted but never accumulated any
    facts or relationships (a hollow shell, e.g. a stray "Andy Jassy" with 0 claims/0 edges).

    Report-only (ACTION_BY_KIND["empty_entity"] == "none"): an honest "worth knowing" signal —
    "these names never grew any knowledge" — that NEVER mutates. Its dedup partner in lint() drops
    the entity's orphan page so a hollow name isn't ALSO framed as a scary "delete this page".

    Set-based NOT EXISTS (no per-node Python loop). Brain-scoped: the outer query filters
    Node.brain_id, and node ids are globally-unique UUIDs, so the correlated subqueries (a claim /
    edge referencing THIS node's id) can only match rows in this brain — no cross-brain leakage."""
    has_claim = exists().where(Claim.node_id == Node.id)
    has_out = exists().where(Edge.src_node_id == Node.id)
    has_in = exists().where(Edge.dst_node_id == Node.id)
    rows = session.execute(
        select(Node).where(Node.brain_id == brain_id)
        .where(~has_claim).where(~has_out).where(~has_in)
    ).scalars().all()
    return [Finding(kind="empty_entity", target_id=str(n.id), subject=n.name) for n in rows]


def _duplicate_types(session: Session, brain_id: uuid.UUID, *, floor: int) -> list[Finding]:
    """F3 — the OPTIONAL vocabulary-consolidation surface. Surface the brain's PENDING
    ``TypeMergeSuggestion`` rows (queued by F2's canonicalize when it sees a semantic look-alike it is
    too conservative to auto-merge) as batched merge PROPOSALS on the Health tab: each finding reads
    "these two types look like the same thing — merge ``<proposed>`` into ``<existing>``?".

    Emits kind ``duplicate_type`` for an entity-type pair and ``duplicate_relation`` for a relation-type
    pair (``TypeMergeSuggestion.kind``). ``target_id`` is the SOURCE (the newly-proposed would-be LOSER,
    mirroring _duplicate_nodes' target=dup convention) and ``related_id`` the TARGET (the existing
    would-be WINNER); ``subject``/``related_label`` are the clean canonical labels the UI renders the
    plain-English before→after from (no jargon). ``duplicate_type`` is actionable (apply routes through
    the reversible ``vocab.apply_type_merge``); ``duplicate_relation`` maps to action "none" — F1 ships a
    reversible merge only for entity types, so relations are surfaced for AWARENESS, never applied.

    RECURRENCE FLOOR (anti-flooding): a suggestion is surfaced ONLY when its source type
    has recurred — ``usage_count >= floor`` — so a one-off document never floods the review queue. NOTE
    (scope): the floor guards THIS suggestion/review surface ONLY — it does NOT gate proposed-type
    CREATION (every novel label still auto-creates a ``proposed`` type; the vocab-size bound is the
    document's count of DISTINCT labels, not attacker-amplifiable per-mention).
    GROUPING: multiple pending suggestions for the SAME source collapse to ONE finding (the highest-
    similarity target), so a burst of look-alikes becomes a small review set. Already-merged sources and
    suggestions whose rows have gone are skipped. Deterministic ordering keeps the review board stable
    across re-scans. Read-only (like every detector) — nothing is applied without the human approve gate."""
    suggestions = session.execute(
        select(TypeMergeSuggestion).where(TypeMergeSuggestion.brain_id == brain_id)
        .where(TypeMergeSuggestion.status == "pending")
    ).scalars().all()

    # Group by (kind, source): keep the single strongest target (highest similarity, uuid tie-break)
    # so a burst of suggestions for one source collapses to one review item.
    best: dict[tuple[str, uuid.UUID], TypeMergeSuggestion] = {}
    for s in suggestions:
        key = (s.kind, s.source_type_id)
        cur = best.get(key)
        rank = (float(s.similarity or 0.0), str(s.target_type_id))
        if cur is None or rank > (float(cur.similarity or 0.0), str(cur.target_type_id)):
            best[key] = s

    out: list[Finding] = []
    for (kind, source_id), s in best.items():
        model = EntityType if kind == "entity" else RelationType
        source = session.get(model, source_id)
        target = session.get(model, s.target_type_id)
        if source is None or target is None:
            continue
        if source.status == STATUS_MERGED:            # already consolidated — nothing to suggest
            continue
        if (source.usage_count or 0) < floor:         # recurrence floor — don't surface a one-off
            continue
        finding_kind = "duplicate_type" if kind == "entity" else "duplicate_relation"
        pct = round(float(s.similarity or 0.0) * 100)
        out.append(Finding(
            kind=finding_kind, target_id=str(source_id), related_id=str(s.target_type_id),
            subject=source.canonical_label, related_label=target.canonical_label,
            detail=f"'{source.canonical_label}' looks like '{target.canonical_label}' ({pct}% similar)"))
    out.sort(key=lambda f: (f.kind, f.subject.lower(), f.target_id))
    return out


def _brain_has_embedded_node(session: Session, brain_id: uuid.UUID) -> bool:
    """Cheap EXISTS guard: does this brain have ANY node carrying an embedding? The vector
    near-dup scan is per-node and issues a pgvector query per embedded node, so on an empty/fresh
    brain (nothing embedded yet) we skip it entirely — no vector work, byte-identical output."""
    return bool(session.execute(
        select(exists().where(Node.brain_id == brain_id).where(Node.embedding.isnot(None)))
    ).scalar())


def lint(session: Session, brain_id: uuid.UUID, *,
         vector_dup_max_distance: float | None = None,
         stale_claim_max_age_days: int | None = None,
         type_merge_recurrence_floor: int | None = None) -> LintReport:
    """Read-only health report. Runs all detectors; mutates nothing.

    Thresholds default from Settings (maintenance_vector_dup_max_distance /
    maintenance_stale_claim_max_age_days / maintenance_type_merge_recurrence_floor) when the caller
    passes None — matching the repo's optional-param-falls-back-to-Settings idiom (see
    ingest/extract.py) so run_lint/run_prune need no change while a test can inject explicit values.
    The per-node vector scan is skipped on a brain with no embedded nodes (fast + byte-identical for
    empty/fresh brains)."""
    if (vector_dup_max_distance is None or stale_claim_max_age_days is None
            or type_merge_recurrence_floor is None):
        from stoa.config import Settings
        settings = Settings()
        if vector_dup_max_distance is None:
            vector_dup_max_distance = settings.maintenance_vector_dup_max_distance
        if stale_claim_max_age_days is None:
            stale_claim_max_age_days = settings.maintenance_stale_claim_max_age_days
        if type_merge_recurrence_floor is None:
            type_merge_recurrence_floor = settings.maintenance_type_merge_recurrence_floor

    findings: list[Finding] = []
    findings += _contradictions(session, brain_id)
    findings += _orphan_pages(session, brain_id)
    findings += _dangling_links(session, brain_id)
    findings += _duplicate_nodes(session, brain_id)
    # Vector near-dup scan only when the brain actually has embedded nodes (guard keeps empty/
    # fresh brains fast — no per-node vector queries — and output byte-identical).
    if _brain_has_embedded_node(session, brain_id):
        findings += _vector_duplicate_nodes(session, brain_id,
                                            max_distance=vector_dup_max_distance)
    findings += _stale_claims(session, brain_id, max_age_days=stale_claim_max_age_days)
    # F3: the OPTIONAL vocabulary-consolidation proposals (pending merge suggestions above the
    # recurrence floor). A cheap query over the tiny per-brain vocab queue; empty for any brain that
    # never queued a semantic look-alike, so it's silent by default.
    findings += _duplicate_types(session, brain_id, floor=type_merge_recurrence_floor)
    # Hollow "empty" entities (no claims, no edges). Report-only, calm — separated OUT of the orphan
    # wall so ~35 hollow names on a real brain aren't framed as "delete 50 pages".
    findings += _empty_entities(session, brain_id)
    # De-dup: an empty entity's page (entities/<slug>.md) is currently ALSO an orphan_page. Surface
    # it AS the empty entity (report-only), never ALSO as a scary "delete this page" orphan. Map each
    # empty entity's name -> its canonical page path via the real slugify (no hand-rolled regex) and
    # drop any orphan_page whose subject (the page path — see _orphan_pages) is in that set.
    empty_ids = {f.target_id for f in findings if f.kind == "empty_entity"}
    empty_page_paths = {f"entities/{slugify(f.subject)}.md"
                        for f in findings if f.kind == "empty_entity"}
    # COLLISION GUARD: slugify is NON-injective, so two distinct node names can collapse to the same
    # page path — e.g. "A/B" and "AB" both -> entities/ab.md, or "C"/"C++"/"C#" -> entities/c.md.
    # Pages carry no node_id (keyed only by (brain_id, path)), so name->slug is the only join. If a
    # NON-empty node's name also slugs to a would-be-dropped path, that orphan_page is a genuine
    # "unlinked page" signal (the page may be that non-empty entity's) and must NOT be hidden. So
    # subtract every non-empty node's page path from the drop-set: only drop an orphan_page whose
    # path maps to an empty entity AND to NO non-empty entity. One brain-scoped name query.
    nonempty_page_paths = {
        f"entities/{slugify(name)}.md"
        for node_id, name in session.execute(
            select(Node.id, Node.name).where(Node.brain_id == brain_id)
        ).all()
        if str(node_id) not in empty_ids
    }
    drop_paths = empty_page_paths - nonempty_page_paths
    findings = [f for f in findings
                if not (f.kind == "orphan_page" and f.subject in drop_paths)]
    return LintReport(findings=findings)
