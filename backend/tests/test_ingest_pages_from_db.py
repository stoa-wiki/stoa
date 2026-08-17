from datetime import datetime, timedelta, timezone

from stoa.ingest.pages import render_entity_page_from_db
from stoa.repository import create_brain
from stoa.models import Node, Claim, Edge, Source


def test_renders_node_with_all_active_claims_and_relations(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    alice = Node(brain_id=b.id, name="Alice", type="person", summary="Engineer")
    acme = Node(brain_id=b.id, name="Acme", type="org")
    db_session.add_all([alice, acme]); db_session.flush()
    db_session.add(Edge(brain_id=b.id, src_node_id=alice.id, dst_node_id=acme.id, relation="works_at"))
    # two active claims from (notionally) different sources + one superseded
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="Joined Acme in 2020", status="active"))
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="Leads the data team", status="active"))
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="OLD wrong fact", status="superseded"))
    db_session.flush()

    body = render_entity_page_from_db(db_session, alice)
    assert "# Alice" in body
    assert "Engineer" in body
    assert "works_at [[acme]]" in body
    # BOTH active claims appear (accumulated across sources) in the live Claims section;
    # the superseded one is excluded from Claims (it may still appear in History below).
    claims_section = body[body.index("## Claims"):body.index("## History")]
    assert "Joined Acme in 2020" in claims_section
    assert "Leads the data team" in claims_section
    assert "OLD wrong fact" not in claims_section


def test_render_is_deterministic_with_multiple_claims_and_edges(db_session):
    # >=2 claims and >=2 edges: the body must be stable across calls (no ORDER BY churn),
    # otherwise re-ingest would needlessly rewrite the page body + embedding.
    b = create_brain(db_session, name="B"); db_session.flush()
    alice = Node(brain_id=b.id, name="Alice", type="person")
    acme = Node(brain_id=b.id, name="Acme", type="org")
    beta = Node(brain_id=b.id, name="Beta", type="org")
    db_session.add_all([alice, acme, beta]); db_session.flush()
    db_session.add(Edge(brain_id=b.id, src_node_id=alice.id, dst_node_id=acme.id, relation="works_at"))
    db_session.add(Edge(brain_id=b.id, src_node_id=alice.id, dst_node_id=beta.id, relation="advises"))
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="Zeta fact", status="active"))
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="Alpha fact", status="active"))
    db_session.flush()

    body1 = render_entity_page_from_db(db_session, alice)
    body2 = render_entity_page_from_db(db_session, alice)
    assert body1 == body2                       # stable across calls
    # claims sorted deterministically (Alpha before Zeta)
    assert body1.index("Alpha fact") < body1.index("Zeta fact")
    # relationships sorted deterministically (advises before works_at)
    assert body1.index("advises") < body1.index("works_at")


def test_entity_page_has_history_section_with_source_attribution(db_session):
    # The entity page shows a chronological ## History of when facts were added and from
    # which source, plus superseded facts noted with when they were retired.
    b = create_brain(db_session, name="B"); db_session.flush()
    s1 = Source(brain_id=b.id, title="Q1 notes.txt", storage_uri="file://1")
    s2 = Source(brain_id=b.id, title="Q2 notes.txt", storage_uri="file://2")
    db_session.add_all([s1, s2]); db_session.flush()
    alice = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(alice); db_session.flush()

    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="Joined Acme in 2020",
                         status="active", source_id=s1.id, created_at=t0))
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="Leads the data team",
                         status="active", source_id=s2.id, created_at=t0 + timedelta(days=30)))
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="OLD wrong fact",
                         status="superseded", source_id=s1.id, created_at=t0,
                         superseded_at=t0 + timedelta(days=30)))
    db_session.flush()

    body = render_entity_page_from_db(db_session, alice)
    assert "## History" in body
    # active facts attributed to their source + date
    assert "Q1 notes.txt" in body
    assert "Q2 notes.txt" in body
    assert "2026-01-01" in body
    # superseded fact is noted as retired (not in the live Claims list, but in History)
    assert "OLD wrong fact" in body
    assert "superseded" in body.lower()
    # chronological: the earlier-added fact appears before the later one in History
    hist = body[body.index("## History"):]
    assert hist.index("Joined Acme in 2020") < hist.index("Leads the data team")


def test_entity_page_history_is_deterministic(db_session):
    # Same-timestamp facts must order deterministically (by text) so re-renders don't churn.
    b = create_brain(db_session, name="B"); db_session.flush()
    s1 = Source(brain_id=b.id, title="src.txt", storage_uri="file://1")
    db_session.add(s1); db_session.flush()
    alice = Node(brain_id=b.id, name="Alice", type="person")
    db_session.add(alice); db_session.flush()
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="Zeta fact",
                         status="active", source_id=s1.id, created_at=t0))
    db_session.add(Claim(brain_id=b.id, node_id=alice.id, text="Alpha fact",
                         status="active", source_id=s1.id, created_at=t0))
    db_session.flush()

    body1 = render_entity_page_from_db(db_session, alice)
    body2 = render_entity_page_from_db(db_session, alice)
    assert body1 == body2
    hist = body1[body1.index("## History"):]
    assert hist.index("Alpha fact") < hist.index("Zeta fact")


def test_extract_wikilink_slugs_parses_and_dedupes():
    from stoa.ingest.pages import extract_wikilink_slugs
    body = "# Alice\n\n## Relationships\n- works_at [[acme]]\n- advises [[Acme]]\n- knows [[bob-smith]]\n"
    slugs = extract_wikilink_slugs(body)
    assert slugs == ["acme", "bob-smith"]   # case-folded + deduped, first-seen order


def test_page_links_materialized_so_linked_pages_are_not_orphans(db_session):
    # Reproduces the prune-deletes-everything bug: after ingest, an entity that is
    # referenced by another page's wikilink must NOT be flagged as an orphan.
    import json
    from stoa.config import Settings
    from stoa.ingest.pipeline import ingest
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.document import MarkItDownConverter
    from stoa.maintenance.detect import lint
    from stoa.models import PageLink
    import tempfile

    b = create_brain(db_session, name="B"); db_session.flush()
    extraction = json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": ""},
                     {"name": "Acme", "type": "org", "summary": ""}],
        "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
        "claims": [],
    })
    with tempfile.TemporaryDirectory() as tmp:
        ingest(session=db_session, settings=Settings(_env_file=None, storage_fs_root=tmp),
               storage=FilesystemStorage(root=tmp), converter=MarkItDownConverter(),
               llm=FakeLLM(responses=[extraction]),
               brain_id=b.id, filename="n.txt", raw_bytes=b"Alice works at Acme.",
               context_note="notes", denoise=False, mode="auto")
        db_session.flush()

    # PageLink rows now exist (alice -> acme), and acme is not an orphan
    assert db_session.query(PageLink).filter_by(brain_id=b.id).count() >= 1
    orphans = {f.detail for f in lint(db_session, b.id).findings if f.kind == "orphan_page"}
    assert not any("acme" in d for d in orphans)   # acme is linked-to, not an orphan
