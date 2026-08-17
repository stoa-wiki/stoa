from stoa.retrieval.graph import extract_subgraph, node_specificity
from stoa.repository import create_brain
from stoa.models import Node, Edge, Claim, Source


def _src(session, brain_id, title):
    s = Source(brain_id=brain_id, title=title, storage_uri=f"mem://{title}")
    session.add(s); session.flush()
    return s


def test_extract_subgraph_full_mode_returns_indexed_nodes_and_edges(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    a = Node(brain_id=b.id, name="A"); c = Node(brain_id=b.id, name="C")
    db_session.add_all([a, c]); db_session.flush()
    db_session.add(Edge(brain_id=b.id, src_node_id=a.id, dst_node_id=c.id, relation="r", weight=2.0))
    db_session.flush()

    sub = extract_subgraph(db_session, [b.id], [a.id], max_nodes=4000, depth=1)
    assert sub.mode == "full"
    assert sub.n == 2
    assert set(sub.node_ids) == {a.id, c.id}
    # one edge, weight carried, indices valid
    (s, d, w), = sub.edges
    assert {s, d} == {sub.node_ids.index(a.id), sub.node_ids.index(c.id)}
    assert w == 2.0
    # seed specificity is keyed by matrix index for the seed node only
    assert sub.node_ids.index(a.id) in sub.seed_specificity


def test_extract_subgraph_bounded_mode_when_over_max(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    a = Node(brain_id=b.id, name="A"); c = Node(brain_id=b.id, name="C")
    far = Node(brain_id=b.id, name="Far")
    db_session.add_all([a, c, far]); db_session.flush()
    db_session.add(Edge(brain_id=b.id, src_node_id=a.id, dst_node_id=c.id, relation="r"))
    db_session.flush()

    # max_nodes=1 forces bounded mode; depth-1 ego-subgraph from A reaches A,C but NOT Far.
    sub = extract_subgraph(db_session, [b.id], [a.id], max_nodes=1, depth=1)
    assert sub.mode == "bounded"
    assert set(sub.node_ids) == {a.id, c.id}
    assert far.id not in sub.node_ids


def test_node_specificity_is_inverse_source_count(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    hub = Node(brain_id=b.id, name="Hub"); rare = Node(brain_id=b.id, name="Rare")
    db_session.add_all([hub, rare]); db_session.flush()
    s1 = _src(db_session, b.id, "d1"); s2 = _src(db_session, b.id, "d2")
    # hub appears in 2 sources -> 0.5; rare in 1 -> 1.0
    db_session.add_all([
        Claim(brain_id=b.id, node_id=hub.id, text="x", source_id=s1.id, status="active"),
        Claim(brain_id=b.id, node_id=hub.id, text="y", source_id=s2.id, status="active"),
        Claim(brain_id=b.id, node_id=rare.id, text="z", source_id=s1.id, status="active"),
    ]); db_session.flush()

    spec = node_specificity(db_session, [b.id], [hub.id, rare.id])
    assert spec[hub.id] == 0.5
    assert spec[rare.id] == 1.0


def test_node_specificity_scoped_to_brain(db_session):
    # A node's specificity must count ONLY claims within the queried brain(s). A claim that
    # somehow carries a different brain_id must not inflate the source count (brain-scope safety).
    from stoa.models import Node, Claim, Source
    b1 = create_brain(db_session, name="B1"); b2 = create_brain(db_session, name="B2")
    db_session.flush()
    n = Node(brain_id=b1.id, name="Shared")
    db_session.add(n); db_session.flush()
    s1 = _src(db_session, b1.id, "in-b1")
    s2 = _src(db_session, b2.id, "in-b2")
    db_session.add_all([
        Claim(brain_id=b1.id, node_id=n.id, text="from b1", source_id=s1.id, status="active"),
        # a stray claim tagged to b2 referencing the same node must be EXCLUDED when querying b1
        Claim(brain_id=b2.id, node_id=n.id, text="from b2", source_id=s2.id, status="active"),
    ]); db_session.flush()

    spec = node_specificity(db_session, [b1.id], [n.id])
    assert spec[n.id] == 1.0   # only the 1 b1-scoped source counts (not 2)
