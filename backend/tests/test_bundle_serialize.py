import uuid
from datetime import datetime, timezone

from stoa.bundle import serialize
from stoa.models import Claim, Edge, Event, Node, Page, Source
from stoa.vocab_models import EntityType, RelationType


def test_node_record_roundtrip():
    nid = uuid.uuid4()
    node = Node(id=nid, brain_id=uuid.uuid4(), type="person", name="Alice",
                aliases=["ally"], summary="An engineer")
    rec = serialize.node_to_record(node)
    assert rec == {"id": str(nid), "type": "person", "name": "Alice",
                   "aliases": ["ally"], "summary": "An engineer",
                   "canonical_type_id": None}   # F4: FK carried (None here — no vocab mapping set)
    assert "embedding" not in rec
    kw = serialize.record_to_node_kwargs(rec)
    assert kw["id"] == nid and kw["name"] == "Alice" and kw["aliases"] == ["ally"]


def test_node_record_empty_aliases():
    node = Node(id=uuid.uuid4(), brain_id=uuid.uuid4(), type="entity", name="X",
                aliases=None, summary="")
    rec = serialize.node_to_record(node)
    assert rec["aliases"] == []


def test_claim_record_nullable_fields_explicit_null():
    cid = uuid.uuid4()
    node_id = uuid.uuid4()
    created = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    claim = Claim(id=cid, brain_id=uuid.uuid4(), node_id=node_id, text="fact",
                  source_id=None, status="active", contradicts=None,
                  created_at=created, superseded_at=None)
    rec = serialize.claim_to_record(claim)
    assert rec["source_id"] is None        # explicit null, not absent
    assert rec["contradicts"] is None
    assert rec["superseded_at"] is None
    assert rec["created_at"] == created.isoformat()
    kw = serialize.record_to_claim_kwargs(rec)
    assert kw["id"] == cid and kw["node_id"] == node_id
    assert kw["source_id"] is None and kw["contradicts"] is None
    assert kw["created_at"] == created and kw["superseded_at"] is None


def test_claim_codec_round_trips_superseded_by():
    older = uuid.uuid4(); newer = uuid.uuid4()
    c = Claim(id=older, node_id=uuid.uuid4(), text="joined 2019",
              status="superseded", superseded_by=newer)
    rec = serialize.claim_to_record(c)
    assert rec["superseded_by"] == str(newer)
    kw = serialize.record_to_claim_kwargs(rec)
    assert kw["superseded_by"] == newer


def test_claim_codec_superseded_by_null_when_absent():
    c = Claim(id=uuid.uuid4(), node_id=uuid.uuid4(), text="x", status="active")
    assert serialize.claim_to_record(c)["superseded_by"] is None
    assert serialize.record_to_claim_kwargs(
        {"id": str(uuid.uuid4()), "node_id": str(uuid.uuid4()), "text": "x"}
    )["superseded_by"] is None


def test_edge_record_roundtrip_with_provenance():
    sid = uuid.uuid4()
    edge = Edge(id=uuid.uuid4(), brain_id=uuid.uuid4(), src_node_id=uuid.uuid4(),
                dst_node_id=uuid.uuid4(), relation="works_at", weight=1.0,
                source_id=sid, created_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    rec = serialize.edge_to_record(edge)
    assert rec["relation"] == "works_at" and rec["source_id"] == str(sid)
    kw = serialize.record_to_edge_kwargs(rec)
    assert kw["source_id"] == sid and kw["weight"] == 1.0


def test_source_record_serializes_bare_keys_not_uris():
    sid = uuid.uuid4()
    src = Source(id=sid, brain_id=uuid.uuid4(), title="doc.txt", context_note="n",
                 description="d", storage_uri="file://brains/B/raw/S/doc.txt",
                 converted_md_uri="file://brains/B/markdown/S/doc.txt.converted.md",
                 denoised_md_uri=None, denoise_enabled=True, content_type="text/plain",
                 status="ingested", ingested_at=None)
    rec = serialize.source_to_record(src)
    assert rec["storage_key"] == "brains/B/raw/S/doc.txt"
    assert rec["converted_md_key"] == "brains/B/markdown/S/doc.txt.converted.md"
    assert rec["denoised_md_key"] is None
    assert "staged_plan" not in rec


def test_source_genre_survives_serialize_roundtrip():
    # Contract lock: the inferred genre lives on Source.content_type and MUST round-trip
    # through export→import so a re-frozen brain keeps its document-type signal.
    sid = uuid.uuid4()
    src = Source(id=sid, brain_id=uuid.uuid4(), title="t.txt",
                 storage_uri="file://brains/B/raw/S/t.txt", content_type="transcript")
    rec = serialize.source_to_record(src)
    assert rec["content_type"] == "transcript"

    # import side is symmetric: kwargs repopulate content_type from the record. key_for only
    # consults storage.bucket (absent ⇒ filesystem scheme), so a bare object stubs it fine.
    class _FsStorage:
        pass
    kw = serialize.record_to_source_kwargs(rec, _FsStorage())
    assert kw["content_type"] == "transcript"


def test_page_and_event_records():
    pg = Page(id=uuid.uuid4(), brain_id=uuid.uuid4(), path="answers/x.md", kind="answer",
              body="# X\n\nbody\n")
    prec = serialize.page_to_record(pg)
    assert prec["path"] == "answers/x.md" and prec["kind"] == "answer" and "embedding" not in prec
    ev = Event(id=uuid.uuid4(), brain_id=uuid.uuid4(), kind="ingest", summary="did a thing",
               ts=datetime(2026, 1, 1, tzinfo=timezone.utc))
    erec = serialize.event_to_record(ev)
    assert erec["kind"] == "ingest" and erec["summary"] == "did a thing"


def test_event_codec_round_trips_actor_id():
    a = uuid.uuid4()
    e = Event(id=uuid.uuid4(), brain_id=uuid.uuid4(), kind="curate", actor_id=a, summary="x")
    rec = serialize.event_to_record(e)
    assert rec["actor_id"] == str(a)
    assert serialize.record_to_event_kwargs(rec)["actor_id"] == a


def test_event_codec_actor_id_null_when_absent():
    # none-mode / legacy rows carry a NULL actor — it must round-trip as explicit null (inert).
    e = Event(id=uuid.uuid4(), brain_id=uuid.uuid4(), kind="ingest", summary="x")
    assert serialize.event_to_record(e)["actor_id"] is None
    assert serialize.record_to_event_kwargs(
        {"id": str(uuid.uuid4()), "kind": "ingest"}
    )["actor_id"] is None


# --- Feature F4: the self-building vocabulary rides the bundle ---
def test_node_record_carries_canonical_type_id():
    """F2 left node.canonical_type_id unserialized; F4 serializes it (as an explicit string uuid),
    so a node's canonical entity-type survives export→import."""
    tid = uuid.uuid4()
    node = Node(id=uuid.uuid4(), brain_id=uuid.uuid4(), type="person", name="Alice",
                canonical_type_id=tid)
    rec = serialize.node_to_record(node)
    assert rec["canonical_type_id"] == str(tid)
    assert serialize.record_to_node_kwargs(rec)["canonical_type_id"] == tid


def test_node_record_canonical_type_id_null_when_absent():
    """A legacy / pre-F node (no canonical FK) serializes an explicit null and round-trips to None
    (reads fall back to the raw type)."""
    node = Node(id=uuid.uuid4(), brain_id=uuid.uuid4(), type="entity", name="X")
    rec = serialize.node_to_record(node)
    assert rec["canonical_type_id"] is None
    assert serialize.record_to_node_kwargs(
        {"id": str(uuid.uuid4()), "name": "X"})["canonical_type_id"] is None


def test_edge_record_carries_canonical_relation_id():
    rid = uuid.uuid4()
    edge = Edge(id=uuid.uuid4(), brain_id=uuid.uuid4(), src_node_id=uuid.uuid4(),
                dst_node_id=uuid.uuid4(), relation="works_at", canonical_relation_id=rid)
    rec = serialize.edge_to_record(edge)
    assert rec["canonical_relation_id"] == str(rid)
    assert serialize.record_to_edge_kwargs(rec)["canonical_relation_id"] == rid


def test_edge_record_canonical_relation_id_null_when_absent():
    edge = Edge(id=uuid.uuid4(), brain_id=uuid.uuid4(), src_node_id=uuid.uuid4(),
                dst_node_id=uuid.uuid4(), relation="rel")
    assert serialize.edge_to_record(edge)["canonical_relation_id"] is None


def test_entity_type_record_roundtrip():
    """A merged entity-type carries EVERY column but the embedding (re-derived on import, house
    convention) + tenant_id/brain_id (stamped on import, never trusted from the bundle)."""
    tid = uuid.uuid4(); mid = uuid.uuid4()
    created = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    et = EntityType(id=tid, brain_id=uuid.uuid4(), tenant_id=uuid.uuid4(),
                    canonical_label="Person", definition="a human", status="merged",
                    merged_into_id=mid, usage_count=5, aliases=["individual"],
                    schema_org_type="Person", wikidata_qid="Q5", created_at=created)
    rec = serialize.entity_type_to_record(et)
    assert rec["id"] == str(tid)
    assert rec["canonical_label"] == "Person" and rec["definition"] == "a human"
    assert rec["status"] == "merged" and rec["merged_into_id"] == str(mid)
    assert rec["usage_count"] == 5 and rec["aliases"] == ["individual"]
    assert rec["schema_org_type"] == "Person" and rec["wikidata_qid"] == "Q5"
    assert rec["created_at"] == created.isoformat()
    assert "embedding" not in rec        # re-derived from label+definition on import
    assert "tenant_id" not in rec        # stamped on import (never trusted from the bundle)
    assert "brain_id" not in rec         # stamped on import
    kw = serialize.record_to_entity_type_kwargs(rec)
    assert kw["id"] == tid and kw["merged_into_id"] == mid and kw["usage_count"] == 5
    assert kw["aliases"] == ["individual"] and kw["schema_org_type"] == "Person"
    assert kw["status"] == "merged" and kw["created_at"] == created


def test_entity_type_record_nullable_fields_explicit_null():
    et = EntityType(id=uuid.uuid4(), brain_id=uuid.uuid4(), canonical_label="Thing",
                    status="seed", merged_into_id=None, usage_count=0, aliases=None,
                    schema_org_type=None, wikidata_qid=None)
    rec = serialize.entity_type_to_record(et)
    assert rec["merged_into_id"] is None       # explicit null = a live survivor
    assert rec["schema_org_type"] is None and rec["wikidata_qid"] is None
    assert rec["aliases"] == []                # None → [] (mirrors node aliases)
    kw = serialize.record_to_entity_type_kwargs(rec)
    assert kw["merged_into_id"] is None and kw["aliases"] == []


def test_relation_type_record_roundtrip_with_endpoints():
    """relation_type additionally carries the domain/range endpoint-type id arrays (bare uuids) —
    serialized as string arrays, scoped on import."""
    tid = uuid.uuid4(); d1 = uuid.uuid4(); r1 = uuid.uuid4()
    rt = RelationType(id=tid, brain_id=uuid.uuid4(), canonical_label="works at",
                      status="approved", usage_count=3, aliases=[],
                      domain_type_ids=[d1], range_type_ids=[r1])
    rec = serialize.relation_type_to_record(rt)
    assert rec["id"] == str(tid) and rec["canonical_label"] == "works at"
    assert rec["domain_type_ids"] == [str(d1)] and rec["range_type_ids"] == [str(r1)]
    assert "embedding" not in rec
    kw = serialize.record_to_relation_type_kwargs(rec)
    assert kw["id"] == tid
    assert kw["domain_type_ids"] == [d1] and kw["range_type_ids"] == [r1]


def test_relation_type_record_null_endpoints():
    rt = RelationType(id=uuid.uuid4(), brain_id=uuid.uuid4(), canonical_label="rel",
                      domain_type_ids=None, range_type_ids=None)
    rec = serialize.relation_type_to_record(rt)
    assert rec["domain_type_ids"] is None and rec["range_type_ids"] is None
    kw = serialize.record_to_relation_type_kwargs(rec)
    assert kw["domain_type_ids"] is None and kw["range_type_ids"] is None


def test_jsonl_codec_roundtrip():
    rows = [{"id": "1", "name": "a"}, {"id": "2", "name": "b"}]
    blob = serialize.dump_jsonl(rows)
    assert isinstance(blob, bytes)
    assert blob.decode().count("\n") == 2          # newline-terminated lines
    assert serialize.load_jsonl(blob) == rows
    assert serialize.load_jsonl(b"") == []          # empty file → empty list
