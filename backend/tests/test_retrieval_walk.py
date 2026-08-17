import uuid
from stoa.config import Settings
from stoa.retrieval.walk import smart_graph_walk
from stoa.retrieval.schemas import SeedHit
from stoa.repository import create_brain
from stoa.models import Node, Edge, Claim, Source


def _src(session, brain_id, title):
    # Source requires storage_uri (NOT NULL); no raw_uri/mime columns (see models.py).
    s = Source(brain_id=brain_id, title=title, storage_uri=f"mem://{title}")
    session.add(s); session.flush()
    return s


def _pool_hit(title, text, ref="r"):
    return SeedHit(kind="chunk", ref_id=ref, brain_id="b", text=text, score=0.0, source_title=title)


def test_walk_promotes_a_bridge_chunk_across_the_graph(db_session):
    # Dana -(leads)- Orion ; Orion's claim is sourced from "orion-spec". Seed only on Dana.
    # PPR reaches Orion; its source "orion-spec" is in the pool below the seeds -> promoted.
    b = create_brain(db_session, name="B"); db_session.flush()
    dana = Node(brain_id=b.id, name="Dana"); orion = Node(brain_id=b.id, name="Orion")
    db_session.add_all([dana, orion]); db_session.flush()
    spec = _src(db_session, b.id, "orion-spec")
    db_session.add(Edge(brain_id=b.id, src_node_id=dana.id, dst_node_id=orion.id, relation="leads"))
    db_session.add(Claim(brain_id=b.id, node_id=orion.id, text="Orion uses Aurora",
                         source_id=spec.id, status="active"))
    db_session.flush()

    pool = [_pool_hit("dana-doc", "Dana leads Orion"),
            _pool_hit("orion-spec", "Orion uses Aurora as system of record", ref="cbridge")]
    existing = [_pool_hit("dana-doc", "Dana leads Orion")]
    res = smart_graph_walk(db_session, Settings(_env_file=None), [b.id], [dana.id],
                           candidate_pool=pool, existing_seeds=existing, query="what does Dana's project use?")
    assert any(s.source_title == "orion-spec" for s in res.promoted_seeds)
    assert res.stage_detail.startswith("ppr (full")
    assert "via graph" in res.note


def test_titles_for_sources_is_brain_scoped(db_session):
    # Defense-in-depth: _titles_for_sources must resolve titles only within the queried brain(s),
    # so a same/other source id from a DIFFERENT brain can never leak in via a future refactor.
    from stoa.retrieval.walk import _titles_for_sources
    b1 = create_brain(db_session, name="B1"); b2 = create_brain(db_session, name="B2")
    db_session.flush()
    s1 = _src(db_session, b1.id, "in-b1")
    s2 = _src(db_session, b2.id, "in-b2")
    # Querying b1 with BOTH ids must return ONLY b1's title (b2's is filtered by brain scope).
    titles = _titles_for_sources(db_session, [b1.id], [str(s1.id), str(s2.id)])
    assert titles == ["in-b1"]


def test_walk_empty_seeds_returns_empty_no_error(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    res = smart_graph_walk(db_session, Settings(_env_file=None), [b.id], [],
                           candidate_pool=[], existing_seeds=[], query="x")
    assert res.graph_nodes == [] and res.promoted_seeds == []


def test_walk_falls_back_to_fixed_hop_on_ppr_failure(db_session, monkeypatch):
    # Force the PPR math to raise; the walk must degrade to expand_graph (today's behavior)
    # and say so transparently — never raise, never an empty graph when seeds exist.
    b = create_brain(db_session, name="B"); db_session.flush()
    a = Node(brain_id=b.id, name="A"); c = Node(brain_id=b.id, name="C")
    db_session.add_all([a, c]); db_session.flush()
    db_session.add(Edge(brain_id=b.id, src_node_id=a.id, dst_node_id=c.id, relation="r"))
    db_session.flush()

    import stoa.retrieval.walk as walk_mod
    def boom(*args, **kwargs):
        raise RuntimeError("ppr exploded")
    monkeypatch.setattr(walk_mod, "personalized_pagerank", boom)

    res = smart_graph_walk(db_session, Settings(_env_file=None), [b.id], [a.id],
                           candidate_pool=[], existing_seeds=[], query="x")
    assert {gn.name for gn in res.graph_nodes} == {"A", "C"}   # fixed-hop result
    assert "fixed-hop fallback" in res.stage_detail
    assert res.promoted_seeds == []


def test_walk_bounded_mode_when_graph_exceeds_max(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    a = Node(brain_id=b.id, name="A"); c = Node(brain_id=b.id, name="C")
    db_session.add_all([a, c]); db_session.flush()
    db_session.add(Edge(brain_id=b.id, src_node_id=a.id, dst_node_id=c.id, relation="r"))
    db_session.flush()
    s = Settings(_env_file=None, ppr_max_nodes=1)              # force bounded
    res = smart_graph_walk(db_session, s, [b.id], [a.id],
                           candidate_pool=[], existing_seeds=[], query="x")
    assert "bounded" in res.stage_detail
    # Guard the NOTE's concern: the ego-subgraph (A -> C at depth 1) still has nodes, so PPR must
    # genuinely RUN in bounded mode — not silently degrade to the fixed-hop fallback.
    assert res.stage_detail.startswith("ppr (bounded")
    assert {gn.name for gn in res.graph_nodes} == {"A", "C"}
