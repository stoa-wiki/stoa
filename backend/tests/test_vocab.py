"""Foundation of the self-building type/relation vocabulary.

Covers the failure modes relevant to the canonicalization CORE (the rest — ingest soft-prior,
Health-tab consolidation UI, portability round-trip, RDF — are out of this module's scope):

  * normalization twins (Person/person/PERSON/persons) auto-alias to ONE type (the ONLY auto-merge);
  * a genuinely novel label → a `proposed` type, ACCEPTED (not force-merged), no review needed;
  * a known-distinct pair (Author vs Editor) does NOT auto-merge — stays two separate types;
  * a mid-band look-alike → a NEW proposed type PLUS a proposed-merge SUGGESTION (never auto-merged);
  * a purely-semantic HIGH match is ALSO only suggested, never auto-aliased (very-conservative posture);
  * apply_type_merge re-points node.canonical_type_id + a query by the winner returns the pre-merge nodes;
  * unmerge fully restores (reversible, lossless); raw node.type is NEVER overwritten throughout;
  * a brand-new brain gets the domain-agnostic seed set;
  * cross-domain parity: identical behavior on a legal-ish and a cooking-ish label set (no domain code).

Embeddings are injected directly (as vectors with controlled cosine geometry) so the band logic is
tested deterministically — the FakeLLM embedder hashes text (not semantically meaningful), so relying
on it for "Author ≈ Editor" would test nothing.
"""
import math
import uuid

import pytest
from sqlalchemy import select

from stoa.models import EntityType, Node, RelationType, TypeMergeSuggestion
from stoa.repository import create_brain
from stoa.vocab import (
    HIGH_SIM,
    SUGGEST_SIM,
    apply_type_merge,
    canonicalize_entity_type,
    canonicalize_relation_type,
    normalize,
    resolve_type,
    seed_entity_types,
    unmerge,
)


# ── vector helpers: a 4-dim vector whose cosine similarity to e0=[1,0,0,0] is exactly `sim` ─────────
def _vec_at_sim(sim: float) -> list[float]:
    return [sim, math.sqrt(max(0.0, 1.0 - sim * sim)), 0.0, 0.0]


E0 = [1.0, 0.0, 0.0, 0.0]           # the "existing type" anchor direction
ORTHO = [0.0, 1.0, 0.0, 0.0]        # cosine 0 → genuinely novel
MID = _vec_at_sim(0.85)             # ≥ SUGGEST_SIM (below HIGH_SIM) → proposed + suggestion
HIGH = _vec_at_sim(0.95)            # ≥ HIGH_SIM but not a normalization twin → still only suggested
# Observed real-Titan bands (grounding): a genuine seed synonym embeds at cosine sim
# ~0.135–0.461 (company→Organization 0.253, individual→Person 0.461); a genuinely-distinct/novel
# label sits at its nearest seed only ~0.061–0.253 (median 0.13). The recalibrated SUGGEST_SIM band
# separates them. These scripted vectors reproduce those observed distances provider-free.
TITAN_SYNONYM = _vec_at_sim(0.25)   # a real seed synonym on Titan → must be SUGGESTED
TITAN_NOVEL = _vec_at_sim(0.13)     # a genuinely-distinct/novel label on Titan → must NOT be suggested


def _new_brain(session):
    b = create_brain(session, name="B")
    session.flush()
    return b


def _mk_type(session, brain, label, *, embedding=None, status="approved"):
    et = EntityType(brain_id=brain.id, canonical_label=label, status=status, embedding=embedding)
    session.add(et)
    session.flush()
    return et


# ── normalize() ─────────────────────────────────────────────────────────────────────────────────
def test_normalize_folds_case_snake_camel_and_plural():
    assert normalize("Person") == normalize("person") == normalize("PERSON") == "person"
    assert normalize("persons") == "person"
    assert normalize("works_at") == normalize("worksAt") == normalize("works at")
    # distinct concepts must NOT collapse
    assert normalize("author") != normalize("editor")
    assert normalize("individual") != normalize("person")


# ── normalization twins are the ONLY auto-merge ───────────────────────────────────────────────────
def test_normalization_twins_auto_alias_to_one_type(db_session):
    brain = _new_brain(db_session)
    person = _mk_type(db_session, brain, "Person")
    ids = set()
    for raw in ("person", "PERSON", "persons"):
        r = canonicalize_entity_type(db_session, brain.id, raw)
        assert r.action == "aliased"
        ids.add(r.type_id)
    assert ids == {person.id}                       # all three fold to the one existing type
    db_session.refresh(person)
    assert person.usage_count == 3                  # usage_count++ on each alias
    # no duplicate rows were created
    rows = db_session.execute(select(EntityType).where(EntityType.brain_id == brain.id)).scalars().all()
    assert len(rows) == 1


# ── genuinely novel type is ACCEPTED as `proposed` (never force-reused) ───────────────────────────
def test_genuinely_novel_type_is_accepted_as_proposed(db_session):
    brain = _new_brain(db_session)
    _mk_type(db_session, brain, "Author", embedding=E0)
    r = canonicalize_entity_type(db_session, brain.id, "Spacecraft", embedding_or_text=ORTHO)
    assert r.action == "created"
    assert r.suggestion_id is None
    new = db_session.get(EntityType, r.type_id)
    assert new.status == "proposed"
    assert new.canonical_label == "Spacecraft"
    # no merge suggestion queued for a clean-novel type
    assert db_session.execute(select(TypeMergeSuggestion)).scalars().all() == []


# ── a known-distinct pair stays SEPARATE (no auto-merge) ──────────────────────────────────────────
def test_distinct_pair_author_editor_do_not_auto_merge(db_session):
    brain = _new_brain(db_session)
    author = _mk_type(db_session, brain, "Author", embedding=E0)
    r = canonicalize_entity_type(db_session, brain.id, "Editor", embedding_or_text=_vec_at_sim(0.70))
    assert r.type_id != author.id                   # NOT aliased onto Author
    assert r.action != "aliased"
    rows = db_session.execute(select(EntityType).where(EntityType.brain_id == brain.id)).scalars().all()
    assert {row.canonical_label for row in rows} == {"Author", "Editor"}   # two distinct types


# ── mid-band look-alike → proposed type + a review SUGGESTION (never auto-merged) ─────────────────
def test_midband_lookalike_creates_proposed_plus_suggestion(db_session):
    brain = _new_brain(db_session)
    org = _mk_type(db_session, brain, "Organization", embedding=E0)
    r = canonicalize_entity_type(db_session, brain.id, "Bureau", embedding_or_text=MID)
    assert r.action == "merge_suggested"
    assert r.type_id != org.id                      # a NEW proposed type was created + returned
    new = db_session.get(EntityType, r.type_id)
    assert new.status == "proposed"
    sug = db_session.get(TypeMergeSuggestion, r.suggestion_id)
    assert sug is not None
    assert sug.status == "pending"
    assert sug.source_type_id == new.id and sug.target_type_id == org.id
    assert SUGGEST_SIM <= sug.similarity < HIGH_SIM


# ── Finding 2: the merge-suggestion band is Titan-calibrated (real synonyms embed LOW) ────────────
def test_titan_band_synonym_is_suggested(db_session):
    """A genuine seed synonym embeds at only ~0.25 cosine sim on the DEFAULT OSS embedder (Titan v2) —
    far below the old 0.80 band, so the F3 "tidy" suggestions never fired (recall 0.0). The recalibrated
    SUGGEST_SIM floor makes a real-synonym-distance pair yield a merge SUGGESTION toward the seed."""
    brain = _new_brain(db_session)
    org = _mk_type(db_session, brain, "Organization", embedding=E0)
    r = canonicalize_entity_type(db_session, brain.id, "company", embedding_or_text=TITAN_SYNONYM)
    assert r.action == "merge_suggested"
    assert r.type_id != org.id                          # a NEW proposed type (never auto-merged)
    sug = db_session.get(TypeMergeSuggestion, r.suggestion_id)
    assert sug is not None and sug.status == "pending"
    assert sug.target_type_id == org.id                 # suggested toward the seed it synonymizes


def test_titan_band_distinct_novel_is_not_suggested(db_session):
    """GUARD (no over-suggestion / no flood): a genuinely-distinct/novel concept sits at its nearest
    seed only ~0.13 on Titan (below SUGGEST_SIM). It must be ACCEPTED as a novel proposed type — NOT
    surfaced as a merge suggestion — so lowering the band for real synonyms does not flood the queue."""
    brain = _new_brain(db_session)
    _mk_type(db_session, brain, "Organization", embedding=E0)
    r = canonicalize_entity_type(db_session, brain.id, "Utensil", embedding_or_text=TITAN_NOVEL)
    assert r.action == "created"
    assert r.suggestion_id is None
    assert db_session.execute(select(TypeMergeSuggestion)).scalars().all() == []


# ── very-conservative: a purely-SEMANTIC high match is suggested, NOT auto-aliased ────────────────
def test_high_semantic_match_is_suggested_not_auto_merged(db_session):
    brain = _new_brain(db_session)
    org = _mk_type(db_session, brain, "Organization", embedding=E0)
    # HIGH cosine but the label is not a normalization twin of "Organization"
    r = canonicalize_entity_type(db_session, brain.id, "Agency", embedding_or_text=HIGH)
    assert r.action == "merge_suggested"
    assert r.type_id != org.id
    assert db_session.get(EntityType, r.type_id).status == "proposed"
    sug = db_session.get(TypeMergeSuggestion, r.suggestion_id)
    assert sug is not None and sug.similarity >= HIGH_SIM


# ── repeated novel label is remembered (aliases to the proposed type, no dup) ─────────────────────
def test_repeated_novel_label_aliases_to_existing_proposed(db_session):
    brain = _new_brain(db_session)
    r1 = canonicalize_entity_type(db_session, brain.id, "Invoice", embedding_or_text=ORTHO)
    assert r1.action == "created"
    r2 = canonicalize_entity_type(db_session, brain.id, "invoice", embedding_or_text=ORTHO)
    assert r2.action == "aliased" and r2.type_id == r1.type_id
    rows = db_session.execute(select(EntityType).where(EntityType.brain_id == brain.id)).scalars().all()
    assert len(rows) == 1 and rows[0].usage_count == 2


# ── apply_type_merge re-points nodes; query-by-winner returns pre-merge nodes; raw preserved ───────
def test_apply_type_merge_repoints_nodes_and_preserves_raw(db_session):
    brain = _new_brain(db_session)
    winner = _mk_type(db_session, brain, "Organization")
    loser = _mk_type(db_session, brain, "Company", status="proposed")
    n_loser = Node(brain_id=brain.id, name="Acme", type="Company", canonical_type_id=loser.id)
    n_winner = Node(brain_id=brain.id, name="Globex", type="Organization", canonical_type_id=winner.id)
    db_session.add_all([n_loser, n_winner])
    db_session.flush()

    def _by_type(tid):
        return set(db_session.execute(
            select(Node.id).where(Node.canonical_type_id == tid)).scalars())

    assert _by_type(winner.id) == {n_winner.id}     # before merge

    apply_type_merge(db_session, loser.id, winner.id)

    db_session.refresh(loser)
    assert loser.merged_into_id == winner.id and loser.status == "merged"
    assert _by_type(winner.id) == {n_loser.id, n_winner.id}   # winner returns pre-merge nodes
    db_session.refresh(n_loser)
    assert n_loser.canonical_type_id == winner.id             # re-pointed
    assert n_loser.type == "Company"                          # raw label NEVER overwritten
    assert resolve_type(db_session, loser.id) == winner.id    # alias chain resolves


# ── unmerge fully reverses the merge (lossless) ───────────────────────────────────────────────────
def test_unmerge_restores_prior_state(db_session):
    brain = _new_brain(db_session)
    winner = _mk_type(db_session, brain, "Organization")
    loser = _mk_type(db_session, brain, "Company", status="proposed")
    n_loser = Node(brain_id=brain.id, name="Acme", type="Company", canonical_type_id=loser.id)
    n_winner = Node(brain_id=brain.id, name="Globex", type="Organization", canonical_type_id=winner.id)
    db_session.add_all([n_loser, n_winner])
    db_session.flush()

    apply_type_merge(db_session, loser.id, winner.id)
    unmerge(db_session, loser.id)

    db_session.refresh(loser); db_session.refresh(n_loser)
    assert loser.merged_into_id is None and loser.status == "proposed"   # status restored
    assert n_loser.canonical_type_id == loser.id                         # node re-pointed back
    assert resolve_type(db_session, loser.id) == loser.id
    # winner keeps only its own node again
    only_winner = set(db_session.execute(
        select(Node.id).where(Node.canonical_type_id == winner.id)).scalars())
    assert only_winner == {n_winner.id}


# ── reversibility: chains are FORBIDDEN + an already-merged loser is refused ──────────────────────
def test_apply_type_merge_refuses_chained_merge(db_session):
    """A→B then B→C is a CHAIN. `remapped_ids` is a stale snapshot, so a chained merge + a non-LIFO
    unmerge silently corrupts node.canonical_type_id. Forbidding chains (refuse when the LOSER is itself
    a merge winner) is the robust invariant — and the refused op must NEVER corrupt node FKs."""
    brain = _new_brain(db_session)
    a = _mk_type(db_session, brain, "A", status="proposed")
    b = _mk_type(db_session, brain, "B", status="proposed")
    c = _mk_type(db_session, brain, "C")
    n_a = Node(brain_id=brain.id, name="na", type="A", canonical_type_id=a.id)
    n_b = Node(brain_id=brain.id, name="nb", type="B", canonical_type_id=b.id)
    db_session.add_all([n_a, n_b]); db_session.flush()

    apply_type_merge(db_session, a.id, b.id)          # A→B (legit); B is now a merge winner
    db_session.refresh(n_a)
    assert n_a.canonical_type_id == b.id

    with pytest.raises(ValueError):                   # B→C would CHAIN through B → refused
        apply_type_merge(db_session, b.id, c.id)

    db_session.refresh(n_a); db_session.refresh(n_b); db_session.refresh(b)
    assert b.merged_into_id is None and b.status != "merged"        # B untouched by the refused op
    assert n_a.canonical_type_id == b.id and n_b.canonical_type_id == b.id   # FKs NOT corrupted
    assert resolve_type(db_session, a.id) == b.id                  # the legit A→B still resolves


def test_apply_type_merge_refuses_already_merged_loser(db_session):
    """Re-merging an already-merged loser is refused (loser.merged_into_id set / status 'merged')."""
    brain = _new_brain(db_session)
    a = _mk_type(db_session, brain, "A", status="proposed")
    b = _mk_type(db_session, brain, "B")
    c = _mk_type(db_session, brain, "C")
    apply_type_merge(db_session, a.id, b.id)          # A→B; A is now 'merged'
    with pytest.raises(ValueError):
        apply_type_merge(db_session, a.id, c.id)      # A already merged → refuse (no silent corruption)


def test_many_losers_into_one_survivor_still_works(db_session):
    """The common 'many→one' consolidation (every loser merges INTO the final survivor, never through an
    intermediate) still works, and unmerge still restores each — the FLAT-merge invariant, not a regression."""
    brain = _new_brain(db_session)
    survivor = _mk_type(db_session, brain, "Organization")
    l1 = _mk_type(db_session, brain, "Company", status="proposed"); l1.usage_count = 3
    l2 = _mk_type(db_session, brain, "Firm", status="proposed"); l2.usage_count = 2
    db_session.flush()
    apply_type_merge(db_session, l1.id, survivor.id)
    apply_type_merge(db_session, l2.id, survivor.id)
    assert resolve_type(db_session, l1.id) == survivor.id
    assert resolve_type(db_session, l2.id) == survivor.id
    db_session.refresh(survivor)
    assert survivor.usage_count == 5                  # 0 + 3 + 2 moved onto the survivor

    unmerge(db_session, l2.id)                         # non-LIFO-safe precisely because merges are FLAT
    db_session.refresh(l1); db_session.refresh(l2)
    assert l2.merged_into_id is None and l2.status == "proposed"
    assert resolve_type(db_session, l1.id) == survivor.id   # l1's independent merge is still intact


# ── concurrency: the read-modify-write is under a per-brain advisory lock ─────────────────────────
def test_apply_type_merge_takes_per_brain_advisory_lock(db_session, monkeypatch):
    """Concurrency: the merge is serialized by the per-brain advisory lock (events._lock_brain), taken for
    the LOSER's brain. This asserts the guard is WIRED; the real two-thread pg17 interleave (that the lock
    is taken FIRST and the loser re-read fresh under it) is proven by
    test_concurrent_same_brain_merge_writes_exactly_one_applied_ledger below."""
    import stoa.vocab as V
    brain = _new_brain(db_session)
    winner = _mk_type(db_session, brain, "Organization")
    loser = _mk_type(db_session, brain, "Company", status="proposed")
    seen: list = []
    monkeypatch.setattr(V, "_lock_brain", lambda s, bid: seen.append(bid))
    apply_type_merge(db_session, loser.id, winner.id)
    assert brain.id in seen, "apply_type_merge must take the per-brain advisory lock"


# ── concurrency RE-ATTACK: two concurrent same-brain merges → exactly ONE applied ledger ──────────
def test_concurrent_same_brain_merge_writes_exactly_one_applied_ledger(db_session, monkeypatch):
    """REAL concurrency on pg17: two threads race to merge the SAME loser in one brain (e.g. two
    `run_prune` calls approving the same `duplicate_type`). The per-brain advisory lock serializes them;
    because `apply_type_merge` takes the lock FIRST and then RE-READS the loser FRESH under it, the second
    thread observes the loser is already merged and REFUSES — so exactly ONE `status='applied'` ledger row
    exists for the loser (the 1:1 reversible invariant) and usage_count moves ONCE.

    Before the lock-then-fresh-read fix, both threads read the loser BEFORE the lock (stale
    merged_into_id=None), so the second lost-updated through its stale snapshot → TWO applied ledger rows
    (the reversal ledger is no longer 1:1). The barrier inside the (patched) lock deterministically forces
    the exact concurrent interleave the re-attack exploited: both workers take their pre-lock read before
    either serializes on the real advisory lock."""
    import threading

    import stoa.vocab as V
    from sqlalchemy.orm import Session
    from stoa.events import _lock_brain as _real_lock_brain
    from stoa.models import TypeMerge

    brain = _new_brain(db_session)
    winner = _mk_type(db_session, brain, "Organization"); winner.usage_count = 0
    loser = _mk_type(db_session, brain, "Company", status="proposed"); loser.usage_count = 5
    db_session.add(Node(brain_id=brain.id, name="Acme", type="Company", canonical_type_id=loser.id))
    db_session.commit()                       # both worker sessions must see the committed base state

    engine = db_session.get_bind()
    loser_id, winner_id = loser.id, winner.id

    barrier = threading.Barrier(2)

    def _barriered_lock(session, bid):
        try:
            barrier.wait(timeout=15)          # both workers have taken their pre-lock read by now
        except threading.BrokenBarrierError:
            pass
        _real_lock_brain(session, bid)        # then serialize on the REAL per-brain advisory lock

    monkeypatch.setattr(V, "_lock_brain", _barriered_lock)

    results: dict[str, str] = {}

    def _worker(name):
        with Session(engine) as s:
            try:
                apply_type_merge(s, loser_id, winner_id)
                s.commit()
                results[name] = "ok"
            except Exception as e:            # noqa: BLE001 — record the refusal shape
                s.rollback()
                results[name] = f"refused:{type(e).__name__}"

    threads = [threading.Thread(target=_worker, args=(n,)) for n in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads), "worker threads deadlocked"

    applied = db_session.execute(
        select(TypeMerge).where(TypeMerge.loser_id == loser_id)
        .where(TypeMerge.status == "applied")).scalars().all()
    assert len(applied) == 1, f"expected exactly ONE applied ledger row, got {len(applied)} ({results})"
    assert list(results.values()).count("ok") == 1, f"exactly one merge should commit: {results}"

    db_session.expire_all()
    db_session.refresh(winner)
    assert winner.usage_count == 5, "loser.usage_count moved onto the survivor exactly once"


# ── DB backstop (belt-and-suspenders, mirrors B₁'s UNIQUE index): one applied ledger per loser ────
def test_type_merge_applied_ledger_unique_per_loser(db_session):
    """A PARTIAL unique index on `type_merge (loser_id) WHERE status='applied'` is the DB backstop: even
    absent the advisory lock (non-Postgres / a future bug), a SECOND applied ledger row for the same loser
    raises IntegrityError rather than silently double-merging. A `reversed` row is EXCLUDED from the index,
    so merge→unmerge→re-merge stays possible."""
    from sqlalchemy.exc import IntegrityError

    from stoa.models import TypeMerge

    brain = _new_brain(db_session)
    winner = _mk_type(db_session, brain, "Organization")
    loser = _mk_type(db_session, brain, "Company", status="proposed")
    db_session.add(TypeMerge(brain_id=brain.id, kind="entity", loser_id=loser.id,
                             winner_id=winner.id, status="applied"))
    db_session.commit()                       # first applied ledger row committed

    db_session.add(TypeMerge(brain_id=brain.id, kind="entity", loser_id=loser.id,
                             winner_id=winner.id, status="applied"))
    with pytest.raises(IntegrityError):       # a 2nd applied row for the SAME loser is refused by the DB
        db_session.flush()
    db_session.rollback()

    # Flip the surviving row to 'reversed' (an unmerge) → a NEW applied row for the same loser is allowed
    # (the partial index excludes 'reversed'), so the reversible merge→unmerge→re-merge cycle still works.
    first = db_session.execute(
        select(TypeMerge).where(TypeMerge.loser_id == loser.id)).scalars().one()
    first.status = "reversed"
    db_session.flush()
    db_session.add(TypeMerge(brain_id=brain.id, kind="entity", loser_id=loser.id,
                             winner_id=winner.id, status="applied"))
    db_session.flush()                        # must NOT raise — the prior row is now 'reversed'


# ── robustness: a non-str alias element must not crash canonicalize ───────────────────────────────
def test_nonstr_alias_element_does_not_crash_canonicalize(db_session):
    """Defense-in-depth: a vocab row whose aliases carry a NON-str element (e.g. 123) must
    not crash a future ingest's canonicalize — normalize/_canonicalize skip non-str aliases."""
    brain = _new_brain(db_session)
    et = _mk_type(db_session, brain, "Person")
    et.aliases = [123, "human"]; db_session.flush()
    r = canonicalize_entity_type(db_session, brain.id, "human")   # must NOT raise
    assert r.type_id == et.id and r.action == "aliased"           # the valid str alias still matches


# ── a brand-new brain gets the domain-agnostic seed set ───────────────────────────────────────────
def test_new_brain_gets_domain_agnostic_seed_set(db_session):
    from stoa.providers.llm import FakeLLM
    brain = _new_brain(db_session)
    embed = FakeLLM(responses=[""]).embed
    seeded = seed_entity_types(db_session, brain, embed_fn=embed)
    assert 8 <= len(seeded) <= 15
    labels = {t.canonical_label for t in seeded}
    assert {"Person", "Organization", "Location", "Event", "Concept",
            "Document", "Product", "Topic", "Task"} <= labels
    assert any(t.status == "seed" for t in seeded) and all(t.status == "seed" for t in seeded)
    assert all(t.embedding is not None and len(t.embedding) > 0 for t in seeded)
    assert any(t.schema_org_type for t in seeded)          # schema.org alignment present
    # a generic fallback exists (Thing / entity)
    assert {"Thing"} & labels


# ── cross-domain parity — identical behavior on legal vs cooking, no domain-specific code ─────────
def test_cross_domain_parity(db_session):
    def _run(anchor_label):
        brain = _new_brain(db_session)
        _mk_type(db_session, brain, anchor_label, embedding=E0)
        return [
            canonicalize_entity_type(db_session, brain.id, anchor_label.lower()).action,       # twin
            canonicalize_entity_type(db_session, brain.id, "Xyzzy" + anchor_label,
                                     embedding_or_text=ORTHO).action,                           # novel
            canonicalize_entity_type(db_session, brain.id, "Near" + anchor_label,
                                     embedding_or_text=MID).action,                             # mid-band
        ]

    legal = _run("Statute")
    cooking = _run("Ingredient")
    assert legal == cooking == ["aliased", "created", "merge_suggested"]


# ── wired e2e: POST /brains seeds the vocabulary over the real transport ──────────────────────────
def test_create_brain_via_api_seeds_vocabulary(client_db):
    r = client_db.post("/brains", json={"name": "Seeded"})
    assert r.status_code == 201, r.text
    bid = uuid.UUID(r.json()["id"])
    with client_db._stoa_session_factory() as s:
        rows = s.execute(select(EntityType).where(EntityType.brain_id == bid)).scalars().all()
    labels = {t.canonical_label for t in rows}
    assert {"Person", "Organization", "Location", "Event", "Concept",
            "Document", "Product", "Topic", "Task"} <= labels
    assert rows and all(t.status == "seed" for t in rows)


# ── relation canonicalization has the same shape + carries domain/range fields (populated later) ──
def test_canonicalize_relation_type_same_shape_with_domain_range(db_session):
    brain = _new_brain(db_session)
    dom = uuid.uuid4(); rng = uuid.uuid4()
    r = canonicalize_relation_type(db_session, brain.id, "works_at", embedding_or_text=ORTHO,
                                   domain_type_ids=[dom], range_type_ids=[rng])
    assert r.action == "created"
    rel = db_session.get(RelationType, r.type_id)
    assert rel.status == "proposed"
    assert rel.domain_type_ids == [dom] and rel.range_type_ids == [rng]
    # a directional twin folds to the same relation (normalize handles snake/camel)
    r2 = canonicalize_relation_type(db_session, brain.id, "worksAt", embedding_or_text=ORTHO)
    assert r2.action == "aliased" and r2.type_id == r.type_id
