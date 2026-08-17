"""Reads resolve the CANONICAL type through the alias chain.

The concepts listing (/concepts + its distinct `types` set) and the interactive graph (/graph) surface a
node's canonical type (resolve_type → the surviving canonical label), so a merged type's nodes appear
under the survivor and filtering-by-type stays consistent. The raw `node.type` is still preserved on the
node (never overwritten). A node with no canonical mapping (legacy / pre-F) falls back to its raw type.
"""
from stoa.models import Brain, EntityType, Node
from stoa.repository import create_brain, graph_for_viz, list_concepts
from stoa.vocab import apply_type_merge


def _brain_with_merged_types(session):
    """Acme(raw 'company')→Company, Globex(raw 'org')→Organization; then merge Company INTO Organization."""
    b = create_brain(session, name="B"); session.flush()
    org = EntityType(brain_id=b.id, canonical_label="Organization", status="approved")
    company = EntityType(brain_id=b.id, canonical_label="Company", status="proposed")
    session.add_all([org, company]); session.flush()
    acme = Node(brain_id=b.id, name="Acme", type="company", canonical_type_id=company.id)
    globex = Node(brain_id=b.id, name="Globex", type="org", canonical_type_id=org.id)
    session.add_all([acme, globex]); session.flush()
    return b, org, company


def test_list_concepts_surfaces_canonical_type_before_and_after_merge(db_session):
    b, org, company = _brain_with_merged_types(db_session)

    page = list_concepts(db_session, b.id)
    assert {c.node.name: c.type_label for c in page.concepts} == {
        "Acme": "Company", "Globex": "Organization"}          # canonical labels, not raw
    assert set(page.types) == {"Company", "Organization"}

    apply_type_merge(db_session, company.id, org.id)           # Company → Organization

    page2 = list_concepts(db_session, b.id)
    assert {c.node.name: c.type_label for c in page2.concepts} == {
        "Acme": "Organization", "Globex": "Organization"}     # merged under the survivor
    assert set(page2.types) == {"Organization"}               # the distinct types set collapses
    assert {c.node.type for c in page2.concepts} == {"company", "org"}   # raw labels preserved


def test_list_concepts_filter_by_survivor_label_returns_pre_merge_nodes(db_session):
    b, org, company = _brain_with_merged_types(db_session)
    apply_type_merge(db_session, company.id, org.id)
    page = list_concepts(db_session, b.id, type_filter="Organization")
    assert {c.node.name for c in page.concepts} == {"Acme", "Globex"}   # filter is canonical-consistent
    assert page.total == 2


def test_graph_for_viz_surfaces_canonical_type_after_merge(db_session):
    b, org, company = _brain_with_merged_types(db_session)
    apply_type_merge(db_session, company.id, org.id)
    g = graph_for_viz(db_session, b.id, max_nodes=200)
    assert {n.type for n in g.nodes} == {"Organization"}      # both nodes under the survivor label


def test_reads_fall_back_to_raw_type_when_unmapped(db_session):
    # A legacy / pre-F node (canonical_type_id NULL) keeps showing its raw type — non-breaking.
    b = create_brain(db_session, name="B"); db_session.flush()
    db_session.add(Node(brain_id=b.id, name="Legacy", type="widget")); db_session.flush()
    page = list_concepts(db_session, b.id)
    assert page.concepts[0].type_label == "widget"
    assert set(page.types) == {"widget"}
    g = graph_for_viz(db_session, b.id, max_nodes=200)
    assert {n.type for n in g.nodes} == {"widget"}


def test_api_concepts_reads_through_alias_after_merge(client_db):
    s = client_db._stoa_session_factory()
    b = Brain(name="B"); s.add(b); s.flush()
    org = EntityType(brain_id=b.id, canonical_label="Organization", status="approved")
    company = EntityType(brain_id=b.id, canonical_label="Company", status="proposed")
    s.add_all([org, company]); s.flush()
    s.add(Node(brain_id=b.id, name="Acme", type="company", canonical_type_id=company.id))
    s.add(Node(brain_id=b.id, name="Globex", type="org", canonical_type_id=org.id))
    s.flush()
    apply_type_merge(s, company.id, org.id)
    s.commit(); bid = str(b.id); s.close()

    body = client_db.get(f"/brains/{bid}/concepts").json()
    assert {c["name"]: c["type"] for c in body["concepts"]} == {
        "Acme": "Organization", "Globex": "Organization"}
    assert set(body["types"]) == {"Organization"}

    g = client_db.get(f"/brains/{bid}/graph").json()
    assert {n["type"] for n in g["nodes"]} == {"Organization"}
