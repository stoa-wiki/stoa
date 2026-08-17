"""The self-building vocabulary rides the portable bundle.

Part 1 (portability): entity_type / relation_type rows + the node/edge canonical FKs survive
export→import losslessly and stay internally consistent (a merged type's `merged_into_id` alias
chain + a node's `canonical_type_id` both resolve to the SAME brain after import).

Part 1 (import trust boundary — the LOAD-BEARING half a red-team probes): the importer BRAIN-SCOPES
every vocab FK. A crafted bundle that points a node's `canonical_type_id`, a type's `merged_into_id`,
an edge's `canonical_relation_id`, or a relation's `domain_type_ids`/`range_type_ids` at ANOTHER
brain's vocab row must be NULLed / dropped — never a cross-brain write. Mirrors the claims-pass
`target.brain_id == brain_id` guard (test_oss_launch_batch_red_team.py) and the events collision guard.

The ledger/suggestion carry decision (documented): `type_merge` (ledger) + `type_merge_suggestion`
(review queue) are instance-local operational state and are NOT carried — the CONSOLIDATED result
travels via `merged_into_id` + the node/edge FKs (which DO travel). A recipient gets the consolidated
vocabulary; un-doing the sender's past merges is not a portability requirement.

Runs against the real testcontainers pg17 fixture (db_session).
"""
from __future__ import annotations

import uuid

import pytest

from stoa.bundle import layout, serialize
from stoa.bundle.export import export_full
from stoa.bundle.importer import import_brain
from stoa.models import Brain, Edge, Node
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain
from stoa.vocab import canonicalize_entity_type, resolve_type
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


# ── helpers ────────────────────────────────────────────────────────────────────────────────────
def _etype(session, brain_id, label, **kw):
    et = EntityType(brain_id=brain_id, canonical_label=label, **kw)
    session.add(et); session.flush()
    return et


def _rtype(session, brain_id, label, **kw):
    rt = RelationType(brain_id=brain_id, canonical_label=label, **kw)
    session.add(rt); session.flush()
    return rt


def _node(session, brain_id, name, *, type_="entity", canonical_type_id=None):
    n = Node(brain_id=brain_id, name=name, type=type_, canonical_type_id=canonical_type_id)
    session.add(n); session.flush()
    return n


def _reimport(session, storage, brain_id):
    session.delete(session.get(Brain, brain_id)); session.flush()
    import_brain(session, storage, FakeLLM(responses=[]), brain_id); session.flush()


# ── Part 1: round-trip ───────────────────────────────────────────────────────────────────────────
def test_vocab_and_canonical_fks_round_trip(db_session, tmp_path):
    """entity_type + relation_type rows + node.canonical_type_id + edge.canonical_relation_id survive
    export→import losslessly, and a merged type's `merged_into_id` alias chain stays internally
    consistent (resolves to the survivor IN THIS brain)."""
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()

    person = _etype(db_session, b.id, "Person", status=STATUS_SEED, usage_count=3,
                    schema_org_type="Person", wikidata_qid="Q215627", aliases=[])
    # a MERGED loser aliased into Person (the reversible alias chain must travel)
    individual = _etype(db_session, b.id, "Individual", status=STATUS_MERGED,
                        merged_into_id=person.id, usage_count=2, aliases=["human"])
    works_at = _rtype(db_session, b.id, "works at", status="approved", usage_count=4,
                      domain_type_ids=[person.id], range_type_ids=[person.id])

    alice = _node(db_session, b.id, "Alice", type_="person", canonical_type_id=person.id)
    acme = _node(db_session, b.id, "Acme", type_="org", canonical_type_id=person.id)
    e = Edge(brain_id=b.id, src_node_id=alice.id, dst_node_id=acme.id, relation="works_at",
             canonical_relation_id=works_at.id)
    db_session.add(e); db_session.flush()
    person_id, individual_id, works_at_id = person.id, individual.id, works_at.id
    alice_id, e_id = alice.id, e.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    _reimport(db_session, storage, b.id)

    # vocab rows restored, by id, with all portable columns
    p2 = db_session.get(EntityType, person_id)
    assert p2 is not None and p2.brain_id == b.id
    assert p2.canonical_label == "Person" and p2.status == STATUS_SEED and p2.usage_count == 3
    assert p2.schema_org_type == "Person" and p2.wikidata_qid == "Q215627"
    assert p2.embedding is not None, "vocab embedding is re-derived on import (label: definition)"

    i2 = db_session.get(EntityType, individual_id)
    assert i2 is not None and i2.status == STATUS_MERGED   # a 'merged' status is preserved (not demoted)
    assert i2.merged_into_id == person_id, "the merged alias chain must survive AND stay in-brain"
    # Bundle-supplied aliases are CLEARED on import (re-learned locally) so an attacker-planted
    # alias can't silently auto-fold future honest ingests. The consolidation RESULT still travels.
    assert (i2.aliases or []) == []
    # the chain resolves to the survivor in this brain
    assert resolve_type(db_session, individual_id) == person_id

    # relation_type + endpoint arrays restored
    r2 = db_session.get(RelationType, works_at_id)
    assert r2 is not None and r2.usage_count == 4
    assert r2.domain_type_ids == [person_id] and r2.range_type_ids == [person_id]
    # An imported 'approved' type is DEMOTED to 'proposed' — only seed + locally-owner-curated
    # vocab feeds the shortlist / carries auto-alias priority; an untrusted bundle cannot plant approved.
    assert r2.status == STATUS_PROPOSED

    # node/edge canonical FKs survive AND point at the restored in-brain vocab (internally consistent)
    a2 = db_session.get(Node, alice_id)
    assert a2.canonical_type_id == person_id
    assert db_session.get(EntityType, a2.canonical_type_id).brain_id == b.id
    ed2 = db_session.get(Edge, e_id)
    assert ed2.canonical_relation_id == works_at_id


def test_ingest_populated_vocab_survives_round_trip(db_session, tmp_path):
    """END-TO-END (verify-the-real-loop): a REAL ingest (F2) stamps node.canonical_type_id via the
    canonicalizer; export → delete → import must preserve the vocabulary + the canonical FKs, and each
    node's canonical type must still resolve to an IN-BRAIN vocab row (internally consistent)."""
    import json

    from stoa.config import Settings
    from stoa.ingest.pipeline import ingest
    from stoa.providers.document import MarkItDownConverter

    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    payload = json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Engineer"},
                     {"name": "Acme", "type": "org", "summary": ""}],
        "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
        "claims": [{"entity": "Alice", "text": "Joined Acme in 2020"}],
    })
    ingest(session=db_session, settings=settings, storage=storage, converter=MarkItDownConverter(),
           llm=FakeLLM(responses=[payload]), brain_id=b.id, filename="s.txt",
           raw_bytes=b"Alice joined Acme in 2020.", context_note="n", description="d",
           denoise=False, mode="auto")
    db_session.flush()

    alice = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    assert alice.canonical_type_id is not None, "F2 ingest must stamp a canonical type"
    vocab_before = db_session.query(EntityType).filter_by(brain_id=b.id).count()
    assert vocab_before > 0

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    _reimport(db_session, storage, b.id)

    alice2 = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    assert alice2.canonical_type_id is not None, "the canonical FK must survive the round-trip"
    et = db_session.get(EntityType, alice2.canonical_type_id)
    assert et is not None and et.brain_id == b.id, "canonical type must resolve within the brain"
    assert db_session.query(EntityType).filter_by(brain_id=b.id).count() == vocab_before


def test_manifest_carries_vocab_counts(db_session, tmp_path):
    import json
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    _etype(db_session, b.id, "Person", status=STATUS_SEED)
    _etype(db_session, b.id, "Org", status=STATUS_SEED)
    _rtype(db_session, b.id, "works at", status="approved")

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    manifest = json.loads(storage.get(layout.brain_json_key(b.id)))
    assert manifest["counts"]["entity_types"] == 2
    assert manifest["counts"]["relation_types"] == 1
    # the vocab jsonl files exist
    ets = serialize.load_jsonl(storage.get(layout.graph_key(b.id, "entity_types")))
    assert {r["canonical_label"] for r in ets} == {"Person", "Org"}


def test_ledger_and_suggestions_not_carried(db_session, tmp_path):
    """DECISION (documented): the type_merge ledger + type_merge_suggestion queue are instance-local
    operational state — NOT carried in the bundle. The consolidated RESULT still travels (merged_into_id
    + node FKs), so a recipient gets the consolidated vocab without the sender's transient review queue
    / reversal ledger."""
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    person = _etype(db_session, b.id, "Person", status=STATUS_SEED)
    loser = _etype(db_session, b.id, "Individual", status=STATUS_MERGED, merged_into_id=person.id)
    db_session.add(TypeMerge(brain_id=b.id, kind="entity", loser_id=loser.id, winner_id=person.id,
                             usage_count_moved=1, remapped_ids=[], status="applied"))
    db_session.add(TypeMergeSuggestion(brain_id=b.id, kind="entity", source_type_id=loser.id,
                                       target_type_id=person.id, similarity=0.85, status="pending"))
    db_session.flush()
    person_id, loser_id = person.id, loser.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    # no ledger / suggestion files are written (instance-local operational state, not carried)
    assert not storage.exists(layout.graph_key(b.id, "type_merges"))
    assert not storage.exists(layout.graph_key(b.id, "type_merge_suggestions"))

    _reimport(db_session, storage, b.id)
    # the consolidated RESULT survived (merged_into_id chain), but the ledger/queue did NOT travel
    assert db_session.get(EntityType, loser_id).merged_into_id == person_id
    assert db_session.query(TypeMerge).filter_by(brain_id=b.id).count() == 0
    assert db_session.query(TypeMergeSuggestion).filter_by(brain_id=b.id).count() == 0


# ── import hardening (untrusted-bundle vocab) ─────────────────────────────────────────────────────
def test_imported_approved_type_is_demoted_and_aliases_cleared(db_session, tmp_path):
    """An untrusted bundle must not plant an approved + auto-aliasing type. On
    import an `approved` type is DEMOTED to `proposed` (only seed + locally-owner-curated vocab feeds the
    shortlist / carries auto-alias priority) and bundle-supplied aliases are CLEARED (re-learned locally),
    so a later honest ingest does NOT silently fold onto the planted type.

    FAILS pre-fix (status stays approved + the planted alias auto-folds a later ingest);
    PASSES post-fix (demoted + aliases cleared → no auto-alias)."""
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    planted = _etype(db_session, b.id, "Staff", status=STATUS_APPROVED, aliases=["employee"])
    planted_id = planted.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    _reimport(db_session, storage, b.id)

    p2 = db_session.get(EntityType, planted_id)
    assert p2.status == STATUS_PROPOSED, "an imported 'approved' type must be demoted to 'proposed'"
    assert (p2.aliases or []) == [], "bundle-supplied aliases must be cleared on import"
    # a later honest ingest of the planted alias label must NOT auto-alias onto the planted type
    r = canonicalize_entity_type(db_session, b.id, "employee")
    assert r.type_id != planted_id and r.action != "aliased"


def test_malformed_vocab_record_yields_clean_rejection(db_session, tmp_path):
    """A malformed vocab record (missing canonical_label) is rejected with a clean
    'invalid bundle' error — never a raw KeyError / DB 500."""
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    _etype(db_session, b.id, "Person", status=STATUS_SEED)
    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    ets = serialize.load_jsonl(storage.get(layout.graph_key(b.id, "entity_types")))
    for rec in ets:
        rec.pop("canonical_label", None)      # TAMPER: drop a required field
    storage.put(layout.graph_key(b.id, "entity_types"), serialize.dump_jsonl(ets))
    with pytest.raises(ValueError, match="invalid bundle"):
        _reimport(db_session, storage, b.id)


# ── Part 1: import trust boundary (crafted-bundle) ─────────────────────────────────────────────────
def test_crafted_canonical_type_id_pointing_at_foreign_brain_is_nulled(db_session, tmp_path):
    """A crafted bundle whose node's `canonical_type_id` points at ANOTHER brain's entity_type must be
    NULLed on import (reads fall back to the raw type) — never a cross-brain FK. Mirrors the claims
    cross-brain guard.

    FAILS pre-fix (the FK is written verbatim → cross-brain link, or an outright FK violation);
    PASSES post-fix (the brain_id scope NULLs it)."""
    storage = FilesystemStorage(root=str(tmp_path))
    # foreign brain with its own vocab row — the illicit target
    victim = create_brain(db_session, name="Victim"); db_session.flush()
    foreign_type = _etype(db_session, victim.id, "Secret", status=STATUS_SEED)
    foreign_type_id = foreign_type.id

    b = create_brain(db_session, name="B"); db_session.flush()
    own_type = _etype(db_session, b.id, "Person", status=STATUS_SEED)
    n = _node(db_session, b.id, "Alice", type_="person", canonical_type_id=own_type.id)
    n_id = n.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    # TAMPER: repoint the node's canonical_type_id at the FOREIGN brain's entity_type
    nodes = serialize.load_jsonl(storage.get(layout.graph_key(b.id, "nodes")))
    for rec in nodes:
        if rec["id"] == str(n_id):
            rec["canonical_type_id"] = str(foreign_type_id)
    storage.put(layout.graph_key(b.id, "nodes"), serialize.dump_jsonl(nodes))

    _reimport(db_session, storage, b.id)

    n2 = db_session.get(Node, n_id)
    assert n2.canonical_type_id is None, "cross-brain canonical_type_id must be NULLed, never linked"
    # the foreign brain's vocab row is untouched
    assert db_session.get(EntityType, foreign_type_id).brain_id == victim.id


def test_crafted_merged_into_id_pointing_at_foreign_brain_is_nulled(db_session, tmp_path):
    """A crafted bundle whose entity_type's `merged_into_id` points at ANOTHER brain's vocab row must
    be NULLed on import (the alias chain must resolve WITHIN the imported brain). Mirrors the claims
    self-FK cross-brain guard."""
    storage = FilesystemStorage(root=str(tmp_path))
    victim = create_brain(db_session, name="Victim"); db_session.flush()
    foreign_type = _etype(db_session, victim.id, "Secret", status=STATUS_SEED)
    foreign_type_id = foreign_type.id

    b = create_brain(db_session, name="B"); db_session.flush()
    person = _etype(db_session, b.id, "Person", status=STATUS_SEED)
    loser = _etype(db_session, b.id, "Individual", status=STATUS_MERGED, merged_into_id=person.id)
    loser_id = loser.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    # TAMPER: repoint loser.merged_into_id at the FOREIGN brain's vocab row
    ets = serialize.load_jsonl(storage.get(layout.graph_key(b.id, "entity_types")))
    for rec in ets:
        if rec["id"] == str(loser_id):
            rec["merged_into_id"] = str(foreign_type_id)
    storage.put(layout.graph_key(b.id, "entity_types"), serialize.dump_jsonl(ets))

    _reimport(db_session, storage, b.id)

    assert db_session.get(EntityType, loser_id).merged_into_id is None, \
        "cross-brain merged_into_id must be NULLed, never linked"
    assert db_session.get(EntityType, foreign_type_id).brain_id == victim.id


def test_crafted_canonical_relation_id_pointing_at_foreign_brain_is_nulled(db_session, tmp_path):
    storage = FilesystemStorage(root=str(tmp_path))
    victim = create_brain(db_session, name="Victim"); db_session.flush()
    foreign_rel = _rtype(db_session, victim.id, "foreign_rel", status="approved")
    foreign_rel_id = foreign_rel.id

    b = create_brain(db_session, name="B"); db_session.flush()
    own_rel = _rtype(db_session, b.id, "works at", status="approved")
    a = _node(db_session, b.id, "Alice"); c = _node(db_session, b.id, "Acme")
    e = Edge(brain_id=b.id, src_node_id=a.id, dst_node_id=c.id, relation="works_at",
             canonical_relation_id=own_rel.id)
    db_session.add(e); db_session.flush()
    e_id = e.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    edges = serialize.load_jsonl(storage.get(layout.graph_key(b.id, "edges")))
    for rec in edges:
        if rec["id"] == str(e_id):
            rec["canonical_relation_id"] = str(foreign_rel_id)
    storage.put(layout.graph_key(b.id, "edges"), serialize.dump_jsonl(edges))

    _reimport(db_session, storage, b.id)

    assert db_session.get(Edge, e_id).canonical_relation_id is None, \
        "cross-brain canonical_relation_id must be NULLed"
    assert db_session.get(RelationType, foreign_rel_id).brain_id == victim.id


def test_crafted_domain_range_type_ids_pointing_at_foreign_brain_are_dropped(db_session, tmp_path):
    """domain_type_ids/range_type_ids are bare-uuid arrays referencing entity_type ids. A crafted
    bundle that includes a FOREIGN brain's entity_type id in either array must have that id dropped on
    import (scoped to the imported brain's entity types) — no cross-brain ref left dangling."""
    storage = FilesystemStorage(root=str(tmp_path))
    victim = create_brain(db_session, name="Victim"); db_session.flush()
    foreign_type = _etype(db_session, victim.id, "Secret", status=STATUS_SEED)
    foreign_type_id = foreign_type.id

    b = create_brain(db_session, name="B"); db_session.flush()
    person = _etype(db_session, b.id, "Person", status=STATUS_SEED)
    rel = _rtype(db_session, b.id, "works at", status="approved",
                 domain_type_ids=[person.id], range_type_ids=[person.id])
    person_id, rel_id = person.id, rel.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    # TAMPER: inject the FOREIGN type id into both endpoint arrays
    rts = serialize.load_jsonl(storage.get(layout.graph_key(b.id, "relation_types")))
    for rec in rts:
        if rec["id"] == str(rel_id):
            rec["domain_type_ids"] = [str(person_id), str(foreign_type_id)]
            rec["range_type_ids"] = [str(foreign_type_id)]
    storage.put(layout.graph_key(b.id, "relation_types"), serialize.dump_jsonl(rts))

    _reimport(db_session, storage, b.id)

    r2 = db_session.get(RelationType, rel_id)
    assert r2.domain_type_ids == [person_id], "foreign endpoint id must be dropped, in-brain kept"
    assert foreign_type_id not in (r2.range_type_ids or []), "foreign endpoint id must be dropped"
    assert db_session.get(EntityType, foreign_type_id).brain_id == victim.id


def test_vocab_id_collision_with_foreign_brain_does_not_reparent(db_session, tmp_path):
    """A crafted bundle whose entity_type id COLLIDES with a DIFFERENT brain's entity_type id must NOT
    rewrite / re-parent that foreign row (mirrors the events cross-brain-collision guard). The foreign
    row keeps its brain_id + label; the colliding bundle row is skipped."""
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    person = _etype(db_session, b.id, "Person", status=STATUS_SEED)
    person_id = person.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")

    # A FOREIGN brain owns a row whose id equals B's Person id (a crafted collision).
    victim = create_brain(db_session, name="Victim"); db_session.flush()
    collide = EntityType(id=person_id, brain_id=victim.id, canonical_label="VictimSecret",
                         status=STATUS_SEED)
    # delete B (and its Person) so the id is free, then plant the foreign collision under Victim
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    db_session.expunge_all()   # clear the deleted Person from the identity map before reusing its id
    db_session.add(collide); db_session.flush()
    assert db_session.get(EntityType, person_id).brain_id == victim.id

    # Re-import B: it must NOT rewrite the foreign row that now holds that id.
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    survivor = db_session.get(EntityType, person_id)
    assert survivor.brain_id == victim.id, "a colliding id must not re-parent the foreign brain's row"
    assert survivor.canonical_label == "VictimSecret", "the foreign row's data must be untouched"


def test_pre_F_legacy_bundle_imports_without_crashing(db_session, tmp_path):
    """A pre-F / legacy bundle has NO entity_types.jsonl/relation_types.jsonl and nodes without a
    canonical FK. It must import cleanly (lazy backfill on re-ingest); a mixed/legacy bundle
    must not crash (the legacy-import lesson)."""
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    n = _node(db_session, b.id, "Alice", type_="person")   # no canonical_type_id
    n_id = n.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    # Simulate an OLD bundle: strip the vocab files entirely + the canonical FK key from nodes.
    storage.delete(layout.graph_key(b.id, "entity_types"))
    storage.delete(layout.graph_key(b.id, "relation_types"))
    nodes = serialize.load_jsonl(storage.get(layout.graph_key(b.id, "nodes")))
    for rec in nodes:
        rec.pop("canonical_type_id", None)
    storage.put(layout.graph_key(b.id, "nodes"), serialize.dump_jsonl(nodes))

    _reimport(db_session, storage, b.id)   # must NOT raise
    n2 = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    assert n2.canonical_type_id is None
    assert db_session.query(EntityType).filter_by(brain_id=b.id).count() == 0
