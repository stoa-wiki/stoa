"""Repository-level tests for the concepts LISTING (list_concepts) — paging, type
filtering, degree + active-claim counts, and brain-scoping (a node in another brain is never
returned). The concept DETAIL view reuses the existing lookup_entity (not re-tested here)."""


def _seed_brain(session, name):
    from stoa.repository import create_brain
    b = create_brain(session, name=name)
    session.flush()
    return b


def test_list_concepts_returns_nodes_with_degree_and_claim_count(db_session):
    from stoa.models import Claim, Edge, Node, Source
    from stoa.repository import list_concepts
    b = _seed_brain(db_session, "B")
    alice = Node(brain_id=b.id, name="Alice", type="person", aliases=["ally"], summary="Engineer")
    acme = Node(brain_id=b.id, name="Acme", type="org", summary="A company")
    beta = Node(brain_id=b.id, name="Beta", type="org")
    db_session.add_all([alice, acme, beta]); db_session.flush()
    src = Source(brain_id=b.id, title="doc", storage_uri="mem://doc"); db_session.add(src); db_session.flush()
    # Alice --works_at--> Acme, Acme --acquired--> Beta  → Alice deg 1, Acme deg 2, Beta deg 1
    db_session.add_all([
        Edge(brain_id=b.id, src_node_id=alice.id, dst_node_id=acme.id, relation="works_at"),
        Edge(brain_id=b.id, src_node_id=acme.id, dst_node_id=beta.id, relation="acquired"),
    ])
    # 2 active claims + 1 superseded on Alice → claim_count counts ACTIVE only (=2)
    db_session.add_all([
        Claim(brain_id=b.id, node_id=alice.id, text="c1", source_id=src.id, status="active"),
        Claim(brain_id=b.id, node_id=alice.id, text="c2", source_id=src.id, status="active"),
        Claim(brain_id=b.id, node_id=alice.id, text="old", source_id=src.id, status="superseded"),
    ])
    db_session.flush()

    page = list_concepts(db_session, b.id)
    by_name = {c.node.name: c for c in page.concepts}
    assert set(by_name) == {"Alice", "Acme", "Beta"}
    assert page.total == 3
    assert by_name["Alice"].degree == 1
    assert by_name["Acme"].degree == 2
    assert by_name["Beta"].degree == 1
    assert by_name["Alice"].claim_count == 2   # superseded excluded
    assert by_name["Acme"].claim_count == 0
    # aliases/summary/type carried through on the node
    assert by_name["Alice"].node.type == "person"
    assert by_name["Alice"].node.summary == "Engineer"
    # distinct types surfaced for filter chips
    assert set(page.types) == {"person", "org"}


def test_list_concepts_filters_by_type(db_session):
    from stoa.models import Node
    from stoa.repository import list_concepts
    b = _seed_brain(db_session, "B")
    db_session.add_all([
        Node(brain_id=b.id, name="Alice", type="person"),
        Node(brain_id=b.id, name="Acme", type="org"),
        Node(brain_id=b.id, name="Beta", type="org"),
    ]); db_session.flush()

    page = list_concepts(db_session, b.id, type_filter="org")
    assert {c.node.name for c in page.concepts} == {"Acme", "Beta"}
    assert page.total == 2   # total reflects the FILTERED set, for correct paging


def test_list_concepts_paginates(db_session):
    from stoa.models import Node
    from stoa.repository import list_concepts
    b = _seed_brain(db_session, "B")
    for i in range(5):
        db_session.add(Node(brain_id=b.id, name=f"N{i}", type="concept"))
    db_session.flush()

    p0 = list_concepts(db_session, b.id, limit=2, offset=0)
    p1 = list_concepts(db_session, b.id, limit=2, offset=2)
    assert len(p0.concepts) == 2
    assert len(p1.concepts) == 2
    assert p0.total == 5 and p1.total == 5
    # deterministic order (name asc) → no overlap across pages
    names0 = {c.node.name for c in p0.concepts}
    names1 = {c.node.name for c in p1.concepts}
    assert names0.isdisjoint(names1)


def test_list_concepts_is_brain_scoped(db_session):
    # A node in brain B must NEVER appear when listing brain A (data-scoping boundary).
    from stoa.models import Node
    from stoa.repository import list_concepts
    a = _seed_brain(db_session, "A")
    other = _seed_brain(db_session, "B")
    db_session.add(Node(brain_id=a.id, name="MineA", type="concept"))
    db_session.add(Node(brain_id=other.id, name="MineB", type="concept"))
    db_session.flush()

    page = list_concepts(db_session, a.id)
    assert {c.node.name for c in page.concepts} == {"MineA"}
    assert page.total == 1


def test_list_concepts_empty_brain(db_session):
    from stoa.repository import list_concepts
    b = _seed_brain(db_session, "Empty")
    page = list_concepts(db_session, b.id)
    assert page.concepts == []
    assert page.total == 0
    assert page.types == []
