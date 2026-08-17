from stoa.ingest.pages import render_pages, slugify
from stoa.ingest.schemas import WritePlan, ReconciledNode, PlannedClaim


def test_slugify():
    assert slugify("Alice Smith") == "alice-smith"
    assert slugify("Acme, Inc.") == "acme-inc"


def test_render_pages_creates_one_page_per_node_with_claims():
    plan = WritePlan(
        nodes=[ReconciledNode(name="Alice", type="person", summary="Engineer")],
        claims=[PlannedClaim(entity_name="Alice", text="Joined Acme in 2020")],
    )
    pages = render_pages(plan)
    alice = next(p for p in pages if p.path == "entities/alice.md")
    assert alice.kind == "entity"
    assert "# Alice" in alice.body
    assert "Joined Acme in 2020" in alice.body


def test_render_pages_links_relationships_as_wikilinks():
    from stoa.ingest.schemas import PlannedEdge
    plan = WritePlan(
        nodes=[ReconciledNode(name="Alice", type="person"),
               ReconciledNode(name="Acme", type="org")],
        edges=[PlannedEdge(source_name="Alice", target_name="Acme", relation="works_at")],
    )
    pages = render_pages(plan)
    alice = next(p for p in pages if p.path == "entities/alice.md")
    assert "[[acme]]" in alice.body or "[[Acme]]" in alice.body
