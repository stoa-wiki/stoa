"""API-contract tests for the concepts listing + graph-data endpoints:
  GET /brains/{id}/concepts   (paged, type-filtered, visibility-scoped)
  GET /brains/{id}/graph      (adaptively bounded nodes+edges, visibility-scoped, focus/depth)

Covers the HTTP shape, paging/filtering, the adaptive node-cap (small→full, large→seeded),
focus/depth expand-on-click, and the AUTHZ boundary (a caller CANNOT read another brain's
nodes/graph — 404, indistinguishable from not-found)."""
import io
import json


# ------------------------- helpers -------------------------

def _seed_ingested_brain(client_db):
    """Ingest a small doc via the API (fake LLM) so the brain has a real extracted graph:
    Alice --works_at--> Acme, plus a claim. Returns the brain id."""
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    extraction = json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Engineer"},
                     {"name": "Acme", "type": "org", "summary": "A company"}],
        "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
        "claims": [{"entity": "Alice", "text": "Joined Acme in 2020"}],
    })
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[extraction])
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    files = [("files", ("notes.txt", io.BytesIO(b"Alice works at Acme."), "text/plain"))]
    data = {"descriptions": json.dumps(["company notes"]), "batch_context": "",
            "denoise": "false", "review": "false"}
    r = client_db.post(f"/brains/{bid}/sources", files=files, data=data)
    assert r.status_code == 202, r.text
    job = client_db.get(f"/ingest-jobs/{r.json()['job_ids'][0]}").json()
    assert job["status"] == "done", job
    return bid


def _seed_nodes(client_db, brain_name, specs, edges=()):
    """Directly seed a brain + nodes(+edges) via the test session factory. `specs` = list of
    (name, type). `edges` = list of (src_name, dst_name, relation). Returns (brain_id, {name:node_id})."""
    from stoa.models import Brain, Edge, Node
    s = client_db._stoa_session_factory()
    b = Brain(name=brain_name); s.add(b); s.flush()
    ids = {}
    for name, type_ in specs:
        n = Node(brain_id=b.id, name=name, type=type_); s.add(n); s.flush()
        ids[name] = n.id
    for src, dst, rel in edges:
        s.add(Edge(brain_id=b.id, src_node_id=ids[src], dst_node_id=ids[dst], relation=rel))
    s.commit()
    bid = str(b.id); s.close()
    return bid, {k: str(v) for k, v in ids.items()}


# ------------------------- concepts listing -------------------------

def test_concepts_lists_extracted_entities(client_db):
    bid = _seed_ingested_brain(client_db)
    r = client_db.get(f"/brains/{bid}/concepts")
    assert r.status_code == 200
    body = r.json()
    names = {c["name"] for c in body["concepts"]}
    assert names == {"Alice", "Acme"}
    assert body["total"] == 2
    alice = next(c for c in body["concepts"] if c["name"] == "Alice")
    # Reads surface the CANONICAL type. The raw type "person" is a normalization
    # twin of the seeded "Person" type, so it maps onto it; "org" is not a twin of "Organization" and is
    # auto-accepted as its own (proposed) type. (The raw labels are still preserved on the nodes.)
    assert alice["type"] == "Person"
    assert alice["summary"] == "Engineer"
    assert alice["degree"] == 1            # works_at -> Acme
    assert alice["claim_count"] == 1       # "Joined Acme in 2020"
    assert alice["id"]                     # stable node id for the detail link
    assert set(body["types"]) == {"Person", "org"}


def test_concepts_type_filter(client_db):
    bid, _ = _seed_nodes(client_db, "F",
                         [("Alice", "person"), ("Acme", "org"), ("Beta", "org")])
    r = client_db.get(f"/brains/{bid}/concepts", params={"type": "org"})
    assert r.status_code == 200
    body = r.json()
    assert {c["name"] for c in body["concepts"]} == {"Acme", "Beta"}
    assert body["total"] == 2


def test_concepts_paginates(client_db):
    bid, _ = _seed_nodes(client_db, "P", [(f"N{i}", "concept") for i in range(5)])
    p0 = client_db.get(f"/brains/{bid}/concepts", params={"limit": 2, "offset": 0}).json()
    p1 = client_db.get(f"/brains/{bid}/concepts", params={"limit": 2, "offset": 2}).json()
    assert len(p0["concepts"]) == 2 and len(p1["concepts"]) == 2
    assert p0["total"] == 5 and p1["total"] == 5
    assert {c["name"] for c in p0["concepts"]}.isdisjoint({c["name"] for c in p1["concepts"]})


def test_concepts_limit_is_clamped(client_db):
    # An abusive ?limit=1000000 must be clamped to the server cap (never OOM the query/client).
    bid, _ = _seed_nodes(client_db, "L", [(f"N{i}", "concept") for i in range(3)])
    r = client_db.get(f"/brains/{bid}/concepts", params={"limit": 10_000_000})
    assert r.status_code == 200                 # clamped, not rejected
    assert len(r.json()["concepts"]) == 3


def test_concepts_empty_brain(client_db):
    bid = client_db.post("/brains", json={"name": "Empty"}).json()["id"]
    r = client_db.get(f"/brains/{bid}/concepts")
    assert r.status_code == 200
    body = r.json()
    assert body["concepts"] == [] and body["total"] == 0 and body["types"] == []


def test_concepts_unknown_brain_is_404(client_db):
    assert client_db.get("/brains/not-a-uuid/concepts").status_code == 404


# ------------------------- graph data -------------------------

def test_graph_small_brain_returns_full(client_db):
    bid = _seed_ingested_brain(client_db)
    r = client_db.get(f"/brains/{bid}/graph")
    assert r.status_code == 200
    g = r.json()
    assert g["mode"] == "full"
    assert g["truncated"] is False
    labels = {n["label"] for n in g["nodes"]}
    assert labels == {"Alice", "Acme"}
    assert g["total_nodes"] == 2
    # exactly the works_at edge, endpoints resolvable to returned node ids
    ids = {n["id"] for n in g["nodes"]}
    assert len(g["edges"]) == 1
    e = g["edges"][0]
    assert e["source"] in ids and e["target"] in ids
    assert e["relation"] == "works_at"


def test_graph_large_brain_seeds_at_cap(client_db, monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "graph_viz_max_nodes", 3, raising=False)
    bid, _ = _seed_nodes(
        client_db, "Big",
        [("Hub", "concept"), ("X", "concept"), ("Y", "concept"), ("Z", "concept"), ("Iso", "concept")],
        edges=[("Hub", "X", "r"), ("Hub", "Y", "r"), ("Hub", "Z", "r")])
    g = client_db.get(f"/brains/{bid}/graph").json()
    assert g["mode"] == "seeded"
    assert g["truncated"] is True
    assert g["total_nodes"] == 5
    assert len(g["nodes"]) == 3
    labels = {n["label"] for n in g["nodes"]}
    assert "Hub" in labels and "Iso" not in labels
    returned = {n["id"] for n in g["nodes"]}
    for e in g["edges"]:
        assert e["source"] in returned and e["target"] in returned


def test_graph_focus_returns_ego_subgraph(client_db):
    # focus mode is keyed on the ?focus param, not the node cap; depth bounds the ego set.
    bid, ids = _seed_nodes(
        client_db, "Chain",
        [("A", "concept"), ("Bn", "concept"), ("C", "concept"), ("D", "concept"), ("E", "concept")],
        edges=[("A", "Bn", "r"), ("Bn", "C", "r"), ("C", "D", "r"), ("D", "E", "r")])
    g = client_db.get(f"/brains/{bid}/graph", params={"focus": ids["Bn"], "depth": 1}).json()
    assert g["mode"] == "focus"
    assert g["focus"] == ids["Bn"]
    labels = {n["label"] for n in g["nodes"]}
    assert labels == {"A", "Bn", "C"}   # depth-1 ego of Bn; D, E unreached


def test_graph_focus_unknown_node_is_404(client_db):
    bid, _ = _seed_nodes(client_db, "F", [("A", "concept")])
    import uuid
    r = client_db.get(f"/brains/{bid}/graph", params={"focus": str(uuid.uuid4())})
    assert r.status_code == 404


def test_graph_empty_brain(client_db):
    bid = client_db.post("/brains", json={"name": "Empty"}).json()["id"]
    g = client_db.get(f"/brains/{bid}/graph").json()
    assert g["nodes"] == [] and g["edges"] == []
    assert g["mode"] == "full" and g["total_nodes"] == 0


def test_graph_unknown_brain_is_404(client_db):
    assert client_db.get("/brains/not-a-uuid/graph").status_code == 404


# ------------------------- authz boundary (visibility scoping) -------------------------

def test_concepts_and_graph_are_visibility_scoped(client_db, monkeypatch):
    """A caller authenticated as identity A (whose token scopes to A's brains) must NOT be able to
    read identity B's brain concepts OR graph — 404 (indistinguishable from not-found), never the
    nodes. This is the tenant-isolation boundary."""
    from stoa.api import deps
    from stoa.auth.tokens import mint_token
    from stoa.models import Brain, Identity as IdentityRow, Node
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    a = IdentityRow(subject="oidc|a", email="a@x.io", is_owner=True)
    b = IdentityRow(subject="oidc|b", email="b@x.io")
    s.add_all([a, b]); s.commit()
    brain_a = Brain(name="A-brain", owner_id=a.id)
    brain_b = Brain(name="B-brain", owner_id=b.id)
    s.add_all([brain_a, brain_b]); s.commit()
    s.add(Node(brain_id=brain_a.id, name="SecretA", type="concept"))
    s.add(Node(brain_id=brain_b.id, name="SecretB", type="concept"))
    s.commit()
    # a read token for identity A across all A's brains
    raw, _ = mint_token(s, a.id, name="a-tok", scope="read", brain_scope=None); s.commit()
    a_id, b_id = str(brain_a.id), str(brain_b.id); s.close()
    hdr = {"Authorization": f"Bearer {raw}"}

    # A can read its own brain's concepts + graph
    assert client_db.get(f"/brains/{a_id}/concepts", headers=hdr).status_code == 200
    assert client_db.get(f"/brains/{a_id}/graph", headers=hdr).status_code == 200
    # A must NOT reach B's brain — 404, and the response body must not leak SecretB
    rc = client_db.get(f"/brains/{b_id}/concepts", headers=hdr)
    rg = client_db.get(f"/brains/{b_id}/graph", headers=hdr)
    assert rc.status_code == 404 and "SecretB" not in rc.text
    assert rg.status_code == 404 and "SecretB" not in rg.text
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_concepts_and_graph_reject_unauthenticated(client_db, monkeypatch):
    # With auth on and no credential, both endpoints 401 (systemic fail-closed net).
    from stoa.api import deps
    from stoa.models import Brain, Identity as IdentityRow, Node
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit()
    brain = Brain(name="B", owner_id=me.id); s.add(brain); s.commit()
    s.add(Node(brain_id=brain.id, name="N", type="concept")); s.commit()
    bid = str(brain.id); s.close()
    assert client_db.get(f"/brains/{bid}/concepts").status_code == 401
    assert client_db.get(f"/brains/{bid}/graph").status_code == 401
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
