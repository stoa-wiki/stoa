import json

from stoa.bundle import layout, serialize
from stoa.bundle.export import export_full
from stoa.bundle.importer import import_brain
from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.models import Brain, Claim, Node, Page
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain


def _ingest(session, bid, tmp, responses, text):
    # Pre-filter OFF: the non-semantic hash embedder + a scripted CONTRADICTS verdict drive
    # supersession through the round-trip; the exhaustive check preserves that intent. (The G2
    # contradiction pre-filter itself is covered in test_ingest_reconcile.py.)
    settings = Settings(_env_file=None, storage_fs_root=str(tmp),
                        reconcile_contradiction_prefilter=False)
    ingest(session=session, settings=settings, storage=FilesystemStorage(root=str(tmp)),
           converter=MarkItDownConverter(), llm=FakeLLM(responses=responses), brain_id=bid,
           filename="s.txt", raw_bytes=text.encode(), context_note="n", description="d",
           denoise=False, mode="auto")
    session.flush()


def test_roundtrip_preserves_supersession_and_answer_page(db_session, tmp_path):
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    # claim, then a contradicting claim -> supersession (contradicts self-FK + superseded_at)
    _ingest(db_session, b.id, tmp_path,
            [json.dumps({"entities": [{"name": "Alice", "type": "person", "summary": ""}],
                         "relationships": [],
                         "claims": [{"entity": "Alice", "text": "Alice is based in NYC"}]})],
            "Alice is based in NYC.")
    _ingest(db_session, b.id, tmp_path,
            [json.dumps({"entities": [{"name": "Alice", "type": "person", "summary": ""}],
                         "relationships": [],
                         "claims": [{"entity": "Alice", "text": "Alice is based in London"}]}),
             "CONTRADICTS"],
            "Alice moved to London.")
    # a filed-back answer page (non-derived) must survive the round-trip
    from stoa.retrieval.pipeline import record_answer
    record_answer(session=db_session, brain_ids=[b.id], question="Where is Alice?",
                  text="Alice is in London.", file_back=True, file_back_title="Where is Alice",
                  llm=FakeLLM(responses=[])); db_session.flush()

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")

    alice = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    old = db_session.query(Claim).filter_by(node_id=alice.id, text="Alice is based in NYC").one()
    new = db_session.query(Claim).filter_by(node_id=alice.id, text="Alice is based in London").one()
    assert old.status == "superseded" and new.contradicts == old.id

    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    old2 = db_session.query(Claim).filter_by(brain_id=b.id, text="Alice is based in NYC").one()
    new2 = db_session.query(Claim).filter_by(brain_id=b.id, text="Alice is based in London").one()
    assert old2.status == "superseded" and old2.superseded_at is not None
    assert new2.contradicts == old2.id                      # self-FK preserved across import
    assert db_session.query(Page).filter_by(brain_id=b.id, path="answers/where-is-alice.md").one()


def test_export_import_preserves_superseded_by(db_session, tmp_path):
    """The superseded_by self-FK must survive export→import — INCLUDING when the referencing (older)
    claim is written/inserted BEFORE the claim it points at (newer). Constructing the older claim
    first makes it sort ahead of newer on export, so the importer meets the self-FK before its target
    row exists (the dangling-FK hazard). The importer must insert with the self-FK NULL first and wire
    it in a second pass — exactly like `contradicts` — so import order can't dangle the FK."""
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    older = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="superseded")
    db_session.add(older); db_session.flush()
    newer = Claim(brain_id=b.id, node_id=n.id, text="joined 2020", status="active")
    db_session.add(newer); db_session.flush()
    older.superseded_by = newer.id; db_session.flush()
    older_id = str(older.id); newer_id = str(newer.id)

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")

    # Prove the export actually emits the FORWARD reference the second-pass importer must tolerate:
    # the older (referencing) claim's record precedes its superseded_by target's. export.py's claim
    # SELECT has no ORDER BY, so this ordering isn't contractually guaranteed — asserting it here keeps
    # the regression teeth: if the emit order ever flipped, a single-pass importer could preserve the
    # FK by luck of row order and this test would silently lose its value. This assertion fails LOUD
    # instead, flagging that the round-trip below no longer exercises the dangling-self-FK hazard.
    claim_ids = [r["id"] for r in serialize.load_jsonl(storage.get(layout.graph_key(b.id, "claims")))]
    assert claim_ids.index(older_id) < claim_ids.index(newer_id), (
        "export must emit the older (referencing) claim before its superseded_by target for this "
        "round-trip to exercise the importer's forward-reference tolerance")

    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    old2 = db_session.query(Claim).filter_by(brain_id=b.id, text="joined 2019").one()
    new2 = db_session.query(Claim).filter_by(brain_id=b.id, text="joined 2020").one()
    assert old2.status == "superseded"
    assert old2.superseded_by == new2.id                    # self-FK preserved across import order


def test_export_import_preserves_event_actor_id(db_session, tmp_path):
    """A curate Event's actor_id (WHO made the knowledge decision) survives export→import so
    attribution travels with the portable bundle — but ONLY when the actor resolves to a LOCAL
    identity (the bundle-import trust boundary: importer.py NULLs a non-local actor_id rather than
    honoring an untrusted bundle-provided id verbatim; see test_oss_launch_batch_red_team). So the
    actor here is a genuine local identity, and it's preserved across the round-trip."""
    from stoa.models import Event, Identity
    storage = FilesystemStorage(root=str(tmp_path))
    who = Identity(subject="oidc|roundtrip-curator", email="rt-curator@x.io", display_name="Curator")
    db_session.add(who); db_session.flush()
    actor = who.id
    b = create_brain(db_session, name="B"); db_session.flush()
    ev = Event(brain_id=b.id, kind="curate", actor_id=actor, summary="Superseded 'x' with 'y'")
    db_session.add(ev); db_session.flush()
    eid = ev.id

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()  # identity survives (not brain-scoped)
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    ev2 = db_session.get(Event, eid)
    assert ev2 is not None and ev2.actor_id == actor        # local-identity actor survives the round-trip
    assert ev2.summary == "Superseded 'x' with 'y'"         # human-readable reason travels too
