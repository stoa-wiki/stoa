import uuid

from stoa.bundle import layout


B = uuid.UUID("11111111-1111-1111-1111-111111111111")


def test_graph_and_wiki_keys():
    assert layout.brain_json_key(B) == f"brains/{B}/brain.json"
    assert layout.graph_key(B, "nodes") == f"brains/{B}/graph/nodes.jsonl"
    assert layout.wiki_entity_key(B, "alice") == f"brains/{B}/wiki/entities/alice.md"
    assert layout.wiki_answer_key(B, "what-is-x") == f"brains/{B}/wiki/answers/what-is-x.md"
    assert layout.wiki_index_key(B) == f"brains/{B}/wiki/index.md"
    assert layout.wiki_log_key(B) == f"brains/{B}/wiki/log.md"


def test_uri_to_key_strips_provider_scheme():
    assert layout.uri_to_key("file://brains/B/raw/S/doc.txt") == "brains/B/raw/S/doc.txt"
    assert layout.uri_to_key("s3://my-bucket/brains/B/raw/S/doc.txt") == "brains/B/raw/S/doc.txt"
    # already a bare key — unchanged
    assert layout.uri_to_key("brains/B/raw/S/doc.txt") == "brains/B/raw/S/doc.txt"
    assert layout.uri_to_key(None) is None


def test_derived_page_kinds():
    assert "entity" in layout.DERIVED_PAGE_KINDS
    assert "answer" not in layout.DERIVED_PAGE_KINDS


def test_schema_version_is_int():
    assert isinstance(layout.SCHEMA_VERSION, int)
