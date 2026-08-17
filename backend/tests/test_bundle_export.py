import json

from stoa.bundle import export, layout, serialize
from stoa.bundle.export import export_full
from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.models import Node
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain


def _build_brain(session, tmp):
    """Ingest one source so the brain has nodes/edges/claims/pages/events."""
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
    return b, storage


def test_export_full_writes_graph_and_wiki(db_session, tmp_path):
    b, storage = _build_brain(db_session, tmp_path)
    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")

    # brain.json manifest with the embedding stamp
    manifest = json.loads(storage.get(layout.brain_json_key(b.id)))
    assert manifest["schema_version"] == layout.SCHEMA_VERSION
    assert manifest["embedding"]["model_id"] == "fake-embedding"
    assert manifest["counts"]["nodes"] == 2

    # graph JSONL is present and lossless-shaped
    nodes = serialize.load_jsonl(storage.get(layout.graph_key(b.id, "nodes")))
    names = {n["name"] for n in nodes}
    assert names == {"Alice", "Acme"}
    claims = serialize.load_jsonl(storage.get(layout.graph_key(b.id, "claims")))
    assert any("Joined Acme in 2020" in c["text"] for c in claims)

    # wiki projection: OKF entity page with frontmatter
    alice_md = storage.get(layout.wiki_entity_key(b.id, "alice")).decode()
    assert alice_md.startswith("---\n")
    assert "type: person" in alice_md
    assert "[[acme]]" in alice_md
    # index + log exist
    assert b"entities/alice.md" in storage.get(layout.wiki_index_key(b.id))
    assert storage.exists(layout.wiki_log_key(b.id))


def test_export_full_writes_graph_jsonld_artifact(db_session, tmp_path):
    """The standards export (W3C JSON-LD) ships INSIDE the bundle at graph/graph.jsonld — a read-only
    mapping over the same graph, alongside the lossless graph/*.jsonl. Nodes are typed resources; each
    claim is a schema:Claim with schema:about → its entity, and provenance (schema:isBasedOn → the
    source it came from)."""
    b, storage = _build_brain(db_session, tmp_path)
    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")

    doc = json.loads(storage.get(layout.graph_jsonld_key(b.id)))
    assert "@context" in doc and "@graph" in doc
    assert doc["@context"]["schema"] == "https://schema.org/"

    ids = {o["@id"] for o in doc["@graph"]}
    alice = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    assert f"stoa:node/{alice.id}" in ids

    claims = [o for o in doc["@graph"] if o.get("@type") == "schema:Claim"]
    assert claims, "no claim resources in the JSON-LD"
    joined = next(c for c in claims if "Joined Acme in 2020" in c.get("schema:text", ""))
    assert joined["schema:about"] == {"@id": f"stoa:node/{alice.id}"}
    # the ingested claim carries provenance to a source resource that is present in the graph
    src_ref = joined["schema:isBasedOn"]["@id"]
    assert src_ref in ids
    assert next(o for o in doc["@graph"] if o["@id"] == src_ref)["@type"] == "schema:CreativeWork"


def test_write_through_touched_only_rerenders_subset(db_session, tmp_path):
    b, storage = _build_brain(db_session, tmp_path)
    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")

    # a spy storage that records which keys get put
    class SpyStorage(FilesystemStorage):
        def __init__(self, root):
            super().__init__(root); self.put_keys = []
        def put(self, key, data):
            self.put_keys.append(key); return super().put(key, data)

    spy = SpyStorage(str(tmp_path))
    alice = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    export.write_through(db_session, spy, b.id, embedding_model_id="fake-embedding",
                         pages="touched", touched_node_ids=[str(alice.id)])
    entity_puts = [k for k in spy.put_keys if "/wiki/entities/" in k]
    assert entity_puts == [layout.wiki_entity_key(b.id, "alice")]   # only Alice re-rendered
    # graph files are still fully rewritten
    assert layout.graph_key(b.id, "nodes") in spy.put_keys


def test_write_through_deletes_removed_slugs(db_session, tmp_path):
    b, storage = _build_brain(db_session, tmp_path)
    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    assert storage.exists(layout.wiki_entity_key(b.id, "acme"))
    export.write_through(db_session, storage, b.id, embedding_model_id="fake-embedding",
                         pages="all", deleted_slugs=["acme"])
    assert not storage.exists(layout.wiki_entity_key(b.id, "acme"))


def test_write_through_best_effort_logs_event_on_storage_failure(db_session, tmp_path):
    from stoa.bundle.hook import write_through_safe
    from stoa.models import Event, Node

    b, storage = _build_brain(db_session, tmp_path)

    class BoomStorage(FilesystemStorage):
        def put(self, key, data):
            raise OSError("disk full")

    alice = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    # must NOT raise — best-effort wrapper swallows + logs
    write_through_safe(db_session, BoomStorage(str(tmp_path)), b.id,
                       embedding_model_id="fake-embedding", touched_node_ids=[str(alice.id)])
    db_session.flush()
    assert db_session.query(Event).filter_by(brain_id=b.id, kind="bundle").count() == 1


def test_write_through_event_summary_is_sanitized(db_session, tmp_path):
    """Defensive (red-team hardening): the bundle-failure Event summary interpolates the
    exception text, which a future storage backend could populate with a user-supplied path/key
    carrying control chars. It renders through the same get_log sink as every other Event, so it is
    run through _safe_log_summary — no CR/LF/NUL survives to spoof a log line or crash the write."""
    from stoa.bundle.hook import write_through_safe
    from stoa.models import Event, Node

    b, storage = _build_brain(db_session, tmp_path)

    class NastyStorage(FilesystemStorage):
        def put(self, key, data):
            raise OSError("boom\r\nFAKE: injected\x00tail")

    alice = db_session.query(Node).filter_by(brain_id=b.id, name="Alice").one()
    write_through_safe(db_session, NastyStorage(str(tmp_path)), b.id,
                       embedding_model_id="fake-embedding", touched_node_ids=[str(alice.id)])
    db_session.flush()
    ev = db_session.query(Event).filter_by(brain_id=b.id, kind="bundle").one()
    assert "\r" not in ev.summary and "\n" not in ev.summary and "\x00" not in ev.summary
    assert "bundle write-through failed" in ev.summary  # the server-composed prefix survives
