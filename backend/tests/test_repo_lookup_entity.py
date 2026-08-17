def test_lookup_entity_returns_node_claims_edges(db_session):
    from stoa.repository import lookup_entity
    from stoa.models import Brain, Node, Claim, Edge
    b = Brain(name="research"); db_session.add(b); db_session.flush()
    acme = Node(brain_id=b.id, name="Acme", aliases=["Acme Corp"], summary="A company.")
    beta = Node(brain_id=b.id, name="Beta"); db_session.add_all([acme, beta]); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=acme.id, text="Acme acquired Beta.", status="active"))
    db_session.add(Edge(brain_id=b.id, src_node_id=acme.id, dst_node_id=beta.id, relation="acquired"))
    db_session.flush()

    res = lookup_entity(db_session, b.id, "Acme")
    assert res is not None
    assert res.node.name == "Acme"
    assert any("acquired Beta" in c.text for c in res.claims)
    assert any(r.relation == "acquired" and r.other_name == "Beta" for r in res.relationships)


def test_lookup_entity_matches_alias_case_insensitively(db_session):
    from stoa.repository import lookup_entity
    from stoa.models import Brain, Node
    b = Brain(name="research"); db_session.add(b); db_session.flush()
    # aliases are stored LOWERCASED by the ingest pipeline (_learn_alias) — mirror that:
    db_session.add(Node(brain_id=b.id, name="Acme", aliases=["acme corp"])); db_session.flush()
    # an agent passes the natural display form; resolution must be case-insensitive on BOTH name+alias
    assert lookup_entity(db_session, b.id, "Acme Corp").node.name == "Acme"
    assert lookup_entity(db_session, b.id, "acme").node.name == "Acme"


def test_lookup_entity_missing_returns_none(db_session):
    from stoa.repository import lookup_entity
    from stoa.models import Brain
    b = Brain(name="research"); db_session.add(b); db_session.flush()
    assert lookup_entity(db_session, b.id, "Ghost") is None
