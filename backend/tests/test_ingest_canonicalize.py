"""Canonicalize on commit: the mapping wired into the ingest commit path.

When a Node is committed its raw `type` is mapped onto the brain's self-building vocabulary and
`node.canonical_type_id` is stamped (a REVERSIBLE mapping; raw `node.type` is NEVER overwritten). Types
are canonicalized FIRST so each Edge's relation is canonicalized with the endpoints' canonical types as
the domain/range disambiguation signal, stamping `edge.canonical_relation_id`.

This rides the NORMAL commit path — so it fires for BOTH auto-ingest and review→approve — and it is
invisible: the user never reviews types separately (the NO-OVERLOAD principle).

Embeddings here go through the FakeLLM hash embedder, so the deterministic normalization-twin fold
(the ONLY auto-merge) is what makes "person" reuse the "Person" seed — the embedding bands are unit-tested
separately in test_vocab.py with controlled vectors.
"""
import json

from sqlalchemy import select

from stoa.config import Settings
from stoa.ingest.pipeline import commit_staged, ingest
from stoa.models import Edge, EntityType, Node, RelationType
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain
from stoa.vocab import seed_entity_types


def _seeded_brain(session):
    """A brain seeded with the domain-agnostic vocabulary, exactly as the create-brain route does."""
    b = create_brain(session, name="B")
    session.flush()
    seed_entity_types(session, b, embed_fn=FakeLLM(responses=[""]).embed)
    session.flush()
    return b


def _ingest(session, tmp_path, brain_id, extraction, *, mode="auto"):
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    return ingest(
        session=session, settings=settings,
        storage=FilesystemStorage(root=str(tmp_path)),
        converter=MarkItDownConverter(),
        llm=FakeLLM(responses=[json.dumps(extraction)]),
        brain_id=brain_id, filename="notes.txt",
        raw_bytes=b"Some text about the entities.",
        context_note="notes", denoise=False, mode=mode,
    )


def test_commit_stamps_canonical_type_id_and_keeps_raw(db_session, tmp_path):
    b = _seeded_brain(db_session)
    _ingest(db_session, tmp_path, b.id, {
        "entities": [{"name": "Alice", "type": "person", "summary": ""}],
        "relationships": [], "claims": []})
    alice = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    assert alice.canonical_type_id is not None       # mapped onto the vocabulary
    assert alice.type == "person"                    # raw label NEVER overwritten


def test_commit_reuses_seed_type_via_normalization_twin(db_session, tmp_path):
    # "person" is a normalization twin of the "Person" seed → auto-aliased onto it (the ONLY auto-merge):
    # NO new type row, and the seed's usage_count is bumped.
    b = _seeded_brain(db_session)
    person_seed = db_session.execute(
        select(EntityType).where(EntityType.brain_id == b.id,
                                 EntityType.canonical_label == "Person")).scalar_one()
    before = db_session.query(EntityType).filter_by(brain_id=b.id).count()
    _ingest(db_session, tmp_path, b.id, {
        "entities": [{"name": "Alice", "type": "person", "summary": ""}],
        "relationships": [], "claims": []})
    alice = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    assert alice.canonical_type_id == person_seed.id          # aliased onto the seed
    assert db_session.query(EntityType).filter_by(brain_id=b.id).count() == before  # no new row
    db_session.refresh(person_seed)
    assert person_seed.usage_count >= 1                        # usage_count++


def test_commit_novel_type_creates_proposed_and_stamps(db_session, tmp_path):
    # A genuinely novel raw type is ACCEPTED as a `proposed` type (no review to ADD) and stamped.
    b = _seeded_brain(db_session)
    _ingest(db_session, tmp_path, b.id, {
        "entities": [{"name": "Widget", "type": "gizmo", "summary": ""}],
        "relationships": [], "claims": []})
    widget = db_session.query(Node).filter_by(brain_id=b.id, name="Widget").one()
    et = db_session.get(EntityType, widget.canonical_type_id)
    assert et is not None
    assert et.canonical_label == "gizmo" and et.status == "proposed"


def test_commit_stamps_edge_relation_with_domain_and_range(db_session, tmp_path):
    # The relation is canonicalized with the endpoints' CANONICAL type ids as domain/range (the
    # disambiguation signal); the raw `relation` label is preserved.
    b = _seeded_brain(db_session)
    _ingest(db_session, tmp_path, b.id, {
        "entities": [{"name": "Alice", "type": "person", "summary": ""},
                     {"name": "Acme", "type": "org", "summary": ""}],
        "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
        "claims": []})
    alice = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    acme = db_session.query(Node).filter_by(brain_id=b.id, name="Acme").one()
    edge = db_session.query(Edge).filter_by(brain_id=b.id).one()
    assert edge.canonical_relation_id is not None
    assert edge.relation == "works_at"                         # raw label preserved
    rel = db_session.get(RelationType, edge.canonical_relation_id)
    assert rel.domain_type_ids == [alice.canonical_type_id]
    assert rel.range_type_ids == [acme.canonical_type_id]


def test_review_approve_path_also_canonicalizes(db_session, tmp_path):
    # Types ride along invisibly on the review→approve path too (no separate type-review step).
    b = _seeded_brain(db_session)
    staged = _ingest(db_session, tmp_path, b.id, {
        "entities": [{"name": "Alice", "type": "person", "summary": ""}],
        "relationships": [], "claims": []}, mode="review")
    assert staged.committed is False
    assert db_session.query(Node).filter_by(brain_id=b.id).count() == 0   # nothing committed yet
    commit_staged(session=db_session,
                  settings=Settings(_env_file=None, storage_fs_root=str(tmp_path)),
                  llm=FakeLLM(responses=[]), source_id=staged.source_id, merges={})
    alice = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    assert alice.canonical_type_id is not None
