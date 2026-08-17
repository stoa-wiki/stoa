import json

from stoa.bundle.export import export_full
from stoa.bundle.importer import import_brain
from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.models import Brain, Chunk, Claim, Edge, Node, Page
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain


class NoCompleteFakeLLM(FakeLLM):
    """Proves import is embed-only: any complete()/stream() call blows up loudly."""
    def stream(self, prompt):
        raise AssertionError("llm.complete()/stream() must not be called during import")


def _build_and_export(session, tmp):
    settings = Settings(_env_file=None, storage_fs_root=str(tmp))
    storage = FilesystemStorage(root=str(tmp))
    b = create_brain(session, name="B"); session.flush()
    payload = json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Engineer"},
                     {"name": "Acme", "type": "org", "summary": ""}],
        "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
        "claims": [{"entity": "Alice", "text": "Joined Acme in 2020"}],
    })
    ingest(session=session, settings=settings, storage=storage, converter=MarkItDownConverter(),
           llm=FakeLLM(responses=[payload]), brain_id=b.id, filename="src.txt",
           raw_bytes=b"Alice joined Acme in 2020.", context_note="n",
           description="seed", denoise=False, mode="auto")
    session.flush()
    export_full(session, storage, b.id, embedding_model_id="fake-embedding")
    return b.id, storage


def test_import_rebuilds_after_full_delete_is_lossless(db_session, tmp_path):
    bid, storage = _build_and_export(db_session, tmp_path)

    # snapshot the graph, then delete the entire brain (cascade wipes every row)
    before_nodes = {n.name for n in db_session.query(Node).filter_by(brain_id=bid)}
    before_claims = {c.text for c in db_session.query(Claim).filter_by(brain_id=bid)}
    before_edges = {(e.relation,) for e in db_session.query(Edge).filter_by(brain_id=bid)}
    db_session.delete(db_session.get(Brain, bid))
    db_session.flush()
    assert db_session.get(Brain, bid) is None

    # rebuild from the bundle with an embed-only LLM
    summary = import_brain(db_session, storage, NoCompleteFakeLLM(responses=[]), bid)
    db_session.flush()

    assert db_session.get(Brain, bid) is not None             # brain id preserved
    assert {n.name for n in db_session.query(Node).filter_by(brain_id=bid)} == before_nodes
    assert {c.text for c in db_session.query(Claim).filter_by(brain_id=bid)} == before_claims
    assert {(e.relation,) for e in db_session.query(Edge).filter_by(brain_id=bid)} == before_edges
    # derived layers rebuilt
    assert db_session.query(Chunk).filter_by(brain_id=bid).count() > 0
    alice = db_session.query(Node).filter_by(brain_id=bid, name="Alice").one()
    assert alice.embedding is not None
    page = db_session.query(Page).filter_by(brain_id=bid, path="entities/alice.md").one()
    assert "Joined Acme in 2020" in page.body


def test_reimport_is_idempotent(db_session, tmp_path):
    bid, storage = _build_and_export(db_session, tmp_path)
    import_brain(db_session, storage, FakeLLM(responses=[]), bid); db_session.flush()
    n1 = db_session.query(Node).filter_by(brain_id=bid).count()
    c1 = db_session.query(Claim).filter_by(brain_id=bid).count()
    import_brain(db_session, storage, FakeLLM(responses=[]), bid); db_session.flush()
    assert db_session.query(Node).filter_by(brain_id=bid).count() == n1
    assert db_session.query(Claim).filter_by(brain_id=bid).count() == c1


def test_import_tolerates_empty_body_page_and_dangling_contradicts(db_session, tmp_path):
    """Guards that import never embeds empty text and never crashes on a dangling contradicts —
    both invisible to FakeLLM, both fatal in production."""
    import json
    from stoa.bundle import layout, serialize
    from stoa.models import Brain, Claim, Node, Page
    import uuid as _uuid

    bid, storage = _build_and_export(db_session, tmp_path)

    # 1) inject a non-derived page with an EMPTY body into pages.jsonl
    pages = serialize.load_jsonl(storage.get(layout.graph_key(bid, "pages")))
    pages.append({"id": str(_uuid.uuid4()), "path": "answers/blank.md", "kind": "answer", "body": ""})
    storage.put(layout.graph_key(bid, "pages"), serialize.dump_jsonl(pages))

    # 2) point one claim's contradicts at a non-existent claim id (dangling)
    claims = serialize.load_jsonl(storage.get(layout.graph_key(bid, "claims")))
    assert claims, "fixture should have at least one claim"
    claims[0]["contradicts"] = str(_uuid.uuid4())   # not present in the bundle
    storage.put(layout.graph_key(bid, "claims"), serialize.dump_jsonl(claims))

    db_session.delete(db_session.get(Brain, bid))
    db_session.flush()

    # An embed-only LLM that REJECTS empty input, like real Bedrock would.
    class StrictEmbedLLM(FakeLLM):
        def embed(self, text):
            if not (text or "").strip():
                raise ValueError("empty inputText rejected (simulating Bedrock Titan)")
            return super().embed(text)

    # must NOT raise
    import_brain(db_session, storage, StrictEmbedLLM(responses=[]), bid)
    db_session.flush()

    # the empty-body page exists with a NULL embedding (not embedded), import survived
    blank = db_session.query(Page).filter_by(brain_id=bid, path="answers/blank.md").one()
    assert blank.embedding is None
    # the dangling contradicts was nulled, not crashed
    c0 = db_session.query(Claim).filter_by(brain_id=bid).first()
    # (no assertion on which claim; the point is import completed without IntegrityError)


def test_import_restores_pinned_embedder_for_fresh_brain(db_session, tmp_path):
    """A bundle stamps its embedder pin into the manifest. On a FRESH-DB import (no pre-existing
    brain row), import_brain must restore that pin — otherwise the brain silently falls back to the
    importing instance's default, breaking the bundle's data-portability promise."""
    from stoa.repository import create_brain
    from stoa.bundle.export import export_full
    from stoa.bundle.importer import import_brain
    from stoa.models import Brain
    from sqlalchemy import delete as _delete

    storage = FilesystemStorage(root=str(tmp_path))
    llm = FakeLLM(responses=[])
    # Titan is 1024-dim and FakeLLM also embeds 1024-dim, so a re-embed during import won't trip
    # BrainEmbedder's dim guard.
    brain = create_brain(db_session, name="P",
                         embed_model_id="bedrock/amazon.titan-embed-text-v2:0", embed_dim=1024)
    db_session.flush()
    bid = brain.id
    export_full(db_session, storage, bid,
                embedding_model_id="bedrock/amazon.titan-embed-text-v2:0")
    # Simulate a fresh DB: remove the brain row (CASCADE clears children), bundle stays in storage.
    db_session.execute(_delete(Brain).where(Brain.id == bid))
    db_session.flush()

    import_brain(db_session, storage, llm, bid)
    db_session.flush()
    b = db_session.get(Brain, bid)
    assert b is not None
    assert b.embed_model_id == "bedrock/amazon.titan-embed-text-v2:0"  # restored from manifest
    assert b.embed_dim == 1024


def test_import_preserves_existing_brain_pin_over_older_bundle(db_session, tmp_path):
    """An EXISTING brain's current pin is its identity — a re-import from an older bundle (stamped
    with a different embedder) must NOT clobber it. Restore-from-manifest applies to fresh brains
    only."""
    from stoa.repository import create_brain
    from stoa.bundle.export import export_full
    from stoa.bundle.importer import import_brain
    from stoa.models import Brain

    storage = FilesystemStorage(root=str(tmp_path))
    llm = FakeLLM(responses=[])
    brain = create_brain(db_session, name="P",
                         embed_model_id="bedrock/amazon.titan-embed-text-v2:0", embed_dim=1024)
    db_session.flush()
    bid = brain.id
    export_full(db_session, storage, bid,
                embedding_model_id="bedrock/amazon.titan-embed-text-v2:0")
    # The brain re-pins to a NEW (also-1024) model after the bundle was written.
    brain.embed_model_id = "bedrock/cohere.embed-english-v3"
    db_session.flush()

    # Re-import over the EXISTING brain: its current pin must survive (not reverted to the older
    # bundle's titan stamp).
    import_brain(db_session, storage, llm, bid)
    db_session.flush()
    b = db_session.get(Brain, bid)
    assert b.embed_model_id == "bedrock/cohere.embed-english-v3"  # current pin preserved


def test_import_does_not_raise_existing_brain_auto_write_from_manifest(db_session, tmp_path):
    """SECURITY (red-team F1): auto_write is the MCP write-posture gate (True = agent writes
    auto-commit without human review). The bundle's brain.json is UNTRUSTED input (cross-instance
    import / restore-from-tampered-backup / the /rebuild route). Re-importing over an EXISTING
    brain whose posture is False must NOT let a manifest that says auto_write=true silently flip it
    to auto-commit — the untrusted party must not elevate the brain's write posture. Mirrors the
    embed_model_id "never clobber an existing pin" rule."""
    from stoa.bundle import layout
    from stoa.bundle.importer import import_brain
    from stoa.models import Brain

    bid, storage = _build_and_export(db_session, tmp_path)
    # The real, owner-set posture on this existing brain is False (the safe default).
    db_session.get(Brain, bid).auto_write = False
    db_session.flush()

    # Craft a TAMPERED manifest that claims auto_write=true (an attacker-authored / tampered bundle).
    manifest = json.loads(storage.get(layout.brain_json_key(bid)).decode("utf-8"))
    manifest["brain"]["auto_write"] = True
    storage.put(layout.brain_json_key(bid), json.dumps(manifest).encode("utf-8"))

    # Re-import over the EXISTING brain: the manifest must NOT raise its posture.
    import_brain(db_session, storage, FakeLLM(responses=[]), bid)
    db_session.flush()
    assert db_session.get(Brain, bid).auto_write is False   # posture preserved, manifest ignored


def test_import_restores_auto_write_from_manifest_for_fresh_brain(db_session, tmp_path):
    """The round-trip: a genuine FRESH import (no existing row — the owner re-importing their
    own bundle onto a fresh DB) legitimately carries the brain's own write posture from the
    manifest. Only an EXISTING brain is protected; a fresh brain takes auto_write=true from its own
    bundle (still defaults False when the manifest omits it)."""
    from stoa.bundle import layout
    from stoa.bundle.importer import import_brain
    from stoa.models import Brain

    bid, storage = _build_and_export(db_session, tmp_path)
    # The owner had auto_write=True; stamp it into the manifest as export would for a True brain.
    manifest = json.loads(storage.get(layout.brain_json_key(bid)).decode("utf-8"))
    manifest["brain"]["auto_write"] = True
    storage.put(layout.brain_json_key(bid), json.dumps(manifest).encode("utf-8"))

    # Simulate a fresh DB: remove the brain row (CASCADE clears children), bundle stays in storage.
    db_session.delete(db_session.get(Brain, bid)); db_session.flush()
    assert db_session.get(Brain, bid) is None

    import_brain(db_session, storage, FakeLLM(responses=[]), bid)
    db_session.flush()
    # Fresh import of the owner's OWN bundle preserves the posture (round-trip, no regression).
    assert db_session.get(Brain, bid).auto_write is True


def test_rebuild_does_not_overwrite_brain_metadata(db_session, tmp_path):
    """A /rebuild whose bundle metadata has DRIFTED from the
    DB (e.g. the owner renamed the brain in the app, then rebuilds from an older bundle) must NOT
    silently overwrite the current name/description/conventions. name/description/conventions are
    manifest-provided brain fields and must join the create-only guard (mirroring auto_write /
    owner_id / embed_model_id): an EXISTING brain KEEPS its current values; the untrusted manifest is
    ignored. Two harms this prevents: (1) a self-hoster loses their rename; (2) when an external layer
    grants the app role SELECT-only on the `brains` table (no UPDATE), a drifted /rebuild emits
    `UPDATE brains` → permission-denied outage (fails CLOSED). No UPDATE for those columns = no
    outage."""
    from sqlalchemy import delete as _delete

    from stoa.bundle import layout
    from stoa.models import Brain, Chunk

    bid, storage = _build_and_export(db_session, tmp_path)

    # Simulate the owner renaming/re-describing the brain in the app AFTER the bundle was written.
    brain = db_session.get(Brain, bid)
    brain.name = "My Renamed Brain"
    brain.description = "d"
    brain.conventions = "c"
    db_session.flush()

    # The (older / drifted) bundle manifest carries DIFFERENT values.
    manifest = json.loads(storage.get(layout.brain_json_key(bid)).decode("utf-8"))
    manifest["brain"]["name"] = "Old Name"
    manifest["brain"]["description"] = "old"
    manifest["brain"]["conventions"] = "old"
    storage.put(layout.brain_json_key(bid), json.dumps(manifest).encode("utf-8"))

    # Prove the content path still runs on the existing brain: wipe chunks, then rebuild.
    db_session.execute(_delete(Chunk).where(Chunk.brain_id == bid))
    db_session.flush()
    assert db_session.query(Chunk).filter_by(brain_id=bid).count() == 0

    # Re-import over the EXISTING brain (a /rebuild): metadata must be preserved.
    import_brain(db_session, storage, NoCompleteFakeLLM(responses=[]), bid)
    db_session.flush()

    brain = db_session.get(Brain, bid)
    assert brain.name == "My Renamed Brain", "rebuild must NOT revert the owner's rename"
    assert brain.description == "d", "rebuild must NOT revert the current description"
    assert brain.conventions == "c", "rebuild must NOT revert the current conventions"
    # …AND the content rebuild still happened (only metadata clobber is stopped, not the rebuild).
    assert db_session.query(Chunk).filter_by(brain_id=bid).count() > 0
    assert db_session.query(Node).filter_by(brain_id=bid).count() > 0


def test_fresh_import_sets_brain_metadata_from_bundle(db_session, tmp_path):
    """The fresh path still works: importing a bundle into a NEW brain_id (no existing row) takes
    name/description/conventions FROM the manifest (mirrors the auto_write fresh-import round-trip)."""
    from stoa.bundle import layout
    from stoa.models import Brain

    bid, storage = _build_and_export(db_session, tmp_path)
    # Give the manifest distinctive values so we can prove they come FROM the bundle.
    manifest = json.loads(storage.get(layout.brain_json_key(bid)).decode("utf-8"))
    manifest["brain"]["name"] = "Bundle Name"
    manifest["brain"]["description"] = "bundle desc"
    manifest["brain"]["conventions"] = "bundle conv"
    storage.put(layout.brain_json_key(bid), json.dumps(manifest).encode("utf-8"))

    # Fresh DB: drop the brain row (CASCADE clears children); the bundle stays on disk.
    db_session.delete(db_session.get(Brain, bid)); db_session.flush()
    assert db_session.get(Brain, bid) is None

    import_brain(db_session, storage, FakeLLM(responses=[]), bid)
    db_session.flush()
    brain = db_session.get(Brain, bid)
    assert brain is not None
    assert brain.name == "Bundle Name"
    assert brain.description == "bundle desc"
    assert brain.conventions == "bundle conv"


def test_import_preserves_brain_created_at(db_session, tmp_path):
    from stoa.models import Brain
    bid, storage = _build_and_export(db_session, tmp_path)
    original = db_session.get(Brain, bid).created_at
    assert original is not None
    db_session.delete(db_session.get(Brain, bid)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), bid); db_session.flush()
    restored = db_session.get(Brain, bid).created_at
    # created_at survives the round-trip (not re-stamped to import time)
    assert restored is not None
    assert abs((restored - original).total_seconds()) < 1
