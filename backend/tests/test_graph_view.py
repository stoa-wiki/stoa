"""Repository-level tests for the graph-for-viz shaping (graph_for_viz). It REUSES the
retrieval subgraph traversal (extract_subgraph's recursive CTE) and shapes the result for the
frontend: nodes (id/label/type) + edges (id/source/target/relation), ADAPTIVELY bounded —
a small brain (<= cap) returns its FULL graph; a large brain returns a bounded view
(top-N-by-degree seed, or a focus ego-subgraph). Brain-scoped throughout."""


def _brain(session, name):
    from stoa.repository import create_brain
    b = create_brain(session, name=name)
    session.flush()
    return b


def _node(session, brain_id, name, type_="concept"):
    from stoa.models import Node
    n = Node(brain_id=brain_id, name=name, type=type_)
    session.add(n); session.flush()
    return n


def _edge(session, brain_id, src, dst, relation="rel"):
    from stoa.models import Edge
    e = Edge(brain_id=brain_id, src_node_id=src.id, dst_node_id=dst.id, relation=relation)
    session.add(e); session.flush()
    return e


def test_graph_for_viz_small_brain_returns_full(db_session):
    from stoa.repository import graph_for_viz
    b = _brain(db_session, "B")
    a = _node(db_session, b.id, "A", "person")
    c = _node(db_session, b.id, "C", "org")
    _edge(db_session, b.id, a, c, "works_at")

    g = graph_for_viz(db_session, b.id, max_nodes=200)
    assert g.mode == "full"
    assert g.truncated is False
    assert g.total_nodes == 2
    assert {n.label for n in g.nodes} == {"A", "C"}
    # node carries the type for the --type-* palette
    assert {n.type for n in g.nodes} == {"person", "org"}
    # one edge, shaped with endpoints + relation label + a stable id
    assert len(g.edges) == 1
    e = g.edges[0]
    ids = {str(a.id), str(c.id)}
    assert {e.source, e.target} == ids
    assert e.relation == "works_at"
    assert e.id


def test_graph_for_viz_large_brain_seeds_top_by_degree(db_session):
    # 5 nodes; hub H connects to 3, mid M to 1, plus isolated. cap=3 → bounded "seeded":
    # the 3 highest-degree nodes + only the edges among THAT set.
    from stoa.repository import graph_for_viz
    b = _brain(db_session, "B")
    h = _node(db_session, b.id, "Hub")
    x = _node(db_session, b.id, "X")
    y = _node(db_session, b.id, "Y")
    z = _node(db_session, b.id, "Z")
    iso = _node(db_session, b.id, "Iso")  # degree 0
    _edge(db_session, b.id, h, x)
    _edge(db_session, b.id, h, y)
    _edge(db_session, b.id, h, z)          # H degree 3; X,Y,Z degree 1; Iso degree 0

    g = graph_for_viz(db_session, b.id, max_nodes=3)
    assert g.mode == "seeded"
    assert g.truncated is True
    assert g.total_nodes == 5
    assert len(g.nodes) == 3
    labels = {n.label for n in g.nodes}
    assert "Hub" in labels          # highest degree always kept
    assert "Iso" not in labels      # degree-0 node excluded from the top-N core
    # every returned edge connects two returned nodes (no dangling endpoints)
    returned = {n.id for n in g.nodes}
    for e in g.edges:
        assert e.source in returned and e.target in returned


def test_graph_for_viz_focus_returns_ego_subgraph(db_session):
    # Chain A-B-C-D-E; cap forces bounded. focus=B, depth=1 → B + its neighbors A,C only.
    from stoa.repository import graph_for_viz
    b = _brain(db_session, "B")
    a = _node(db_session, b.id, "A")
    bn = _node(db_session, b.id, "Bn")
    c = _node(db_session, b.id, "C")
    d = _node(db_session, b.id, "D")
    e = _node(db_session, b.id, "E")
    _edge(db_session, b.id, a, bn)
    _edge(db_session, b.id, bn, c)
    _edge(db_session, b.id, c, d)
    _edge(db_session, b.id, d, e)

    # focus mode is keyed on focus_node_id, not on total-vs-cap; a generous cap so the point
    # under test is the DEPTH bound (ego), not the node cap (covered separately below).
    g = graph_for_viz(db_session, b.id, max_nodes=200, focus_node_id=bn.id, depth=1)
    assert g.mode == "focus"
    assert g.focus == str(bn.id)
    labels = {n.label for n in g.nodes}
    assert labels == {"A", "Bn", "C"}   # depth-1 ego of B; D,E unreached
    assert "D" not in labels and "E" not in labels


def test_graph_for_viz_focus_caps_a_hub(db_session):
    # A focus node with many depth-1 neighbors is still capped to max_nodes (a hub can't blow the
    # payload); the focus node itself is always kept.
    from stoa.repository import graph_for_viz
    b = _brain(db_session, "B")
    hub = _node(db_session, b.id, "Hub")
    for i in range(10):
        leaf = _node(db_session, b.id, f"L{i}")
        _edge(db_session, b.id, hub, leaf)

    g = graph_for_viz(db_session, b.id, max_nodes=4, focus_node_id=hub.id, depth=1)
    assert g.mode == "focus"
    assert g.truncated is True
    assert len(g.nodes) == 4
    assert "Hub" in {n.label for n in g.nodes}   # highest degree → always retained


def test_graph_for_viz_focus_depth_reaches_further(db_session):
    from stoa.repository import graph_for_viz
    b = _brain(db_session, "B")
    a = _node(db_session, b.id, "A")
    bn = _node(db_session, b.id, "Bn")
    c = _node(db_session, b.id, "C")
    d = _node(db_session, b.id, "D")
    _edge(db_session, b.id, a, bn)
    _edge(db_session, b.id, bn, c)
    _edge(db_session, b.id, c, d)

    # force bounded (cap below total), depth 2 from A reaches A,Bn,C but not D
    g = graph_for_viz(db_session, b.id, max_nodes=3, focus_node_id=a.id, depth=2)
    labels = {n.label for n in g.nodes}
    assert "C" in labels
    assert "D" not in labels


def test_graph_for_viz_is_brain_scoped(db_session):
    # A focus/seed traversal must never cross into another brain's nodes or edges.
    from stoa.repository import graph_for_viz
    a = _brain(db_session, "A")
    other = _brain(db_session, "B")
    na = _node(db_session, a.id, "MineA")
    nb = _node(db_session, other.id, "MineB")
    # a stray cross-brain edge must not leak the other brain's node into A's graph
    from stoa.models import Edge
    db_session.add(Edge(brain_id=a.id, src_node_id=na.id, dst_node_id=nb.id, relation="x"))
    db_session.flush()

    g = graph_for_viz(db_session, a.id, max_nodes=200)
    assert {n.label for n in g.nodes} == {"MineA"}
    # the cross-brain edge is dropped (dst not in A's node set)
    assert g.edges == []


def test_graph_for_viz_empty_brain(db_session):
    from stoa.repository import graph_for_viz
    b = _brain(db_session, "Empty")
    g = graph_for_viz(db_session, b.id, max_nodes=200)
    assert g.nodes == [] and g.edges == []
    assert g.mode == "full"
    assert g.total_nodes == 0
    assert g.truncated is False


def test_graph_for_viz_caps_edges(db_session):
    # A dense small graph whose edge count exceeds max_edges is truncated (client-payload guard).
    from stoa.repository import graph_for_viz
    b = _brain(db_session, "B")
    nodes = [_node(db_session, b.id, f"N{i}") for i in range(6)]
    # complete-ish graph: many edges
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            _edge(db_session, b.id, nodes[i], nodes[j])
    g = graph_for_viz(db_session, b.id, max_nodes=200, max_edges=3)
    assert len(g.edges) == 3
    assert g.truncated is True
