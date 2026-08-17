import yaml

from stoa.bundle import okf


def test_render_okf_page_has_valid_frontmatter_and_required_type():
    body = "# Alice\n\nAn engineer\n\n## Relationships\n- works_at [[acme]]\n"
    out = okf.render_okf_page(node_type="person", node_id="abc-123", title="Alice",
                              source_titles=["doc1.txt", "doc2.txt"],
                              created="2026-01-01", updated="2026-02-01", body=body)
    assert out.startswith("---\n")
    fm_text, _, rendered_body = out[4:].partition("\n---\n")
    fm = yaml.safe_load(fm_text)
    assert fm["type"] == "person"          # OKF REQUIRES a `type` field
    assert fm["id"] == "abc-123"
    assert fm["title"] == "Alice"
    assert fm["sources"] == ["doc1.txt", "doc2.txt"]
    # the original body (with wikilinks) is preserved after the frontmatter
    assert "## Relationships" in rendered_body
    assert "[[acme]]" in rendered_body


def test_render_index_lists_page_paths():
    out = okf.render_index([("entities/alice.md", "entity"), ("answers/x.md", "answer")])
    assert "entities/alice.md" in out
    assert "answers/x.md" in out


def test_render_log_lists_events_newest_first():
    out = okf.render_log([("2026-02-01", "ingest", "Ingested doc2"),
                          ("2026-01-01", "ingest", "Ingested doc1")])
    # first listed line is the newest
    assert out.index("Ingested doc2") < out.index("Ingested doc1")
