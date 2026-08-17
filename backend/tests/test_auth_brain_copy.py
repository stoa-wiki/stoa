def test_copy_brain_assigns_caller_as_owner_and_duplicates_graph(client_db, monkeypatch):
    from stoa.api import deps
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    from stoa.models import Identity as IdentityRow, Brain, Node
    import uuid as _uuid
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit()
    src = Brain(name="orig", owner_id=me.id); s.add(src); s.commit()
    # seed a couple of graph rows so we can prove the copy duplicated them
    s.add(Node(brain_id=src.id, name="Alice", type="entity"))
    s.add(Node(brain_id=src.id, name="Bob", type="entity")); s.commit()
    src_id = str(src.id); me_id = me.id; s.close()

    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", source="oidc")
    r = client_db.post(f"/brains/{src_id}/copy", json={"name": "orig (copy)"})
    assert r.status_code == 201
    new_id = r.json()["id"]
    assert new_id != src_id

    s = client_db._stoa_session_factory()
    copy = s.get(Brain, _uuid.UUID(new_id))
    assert copy.owner_id == me_id and copy.name == "orig (copy)"
    # graph rows duplicated under the new brain id
    new_nodes = s.query(Node).filter(Node.brain_id == _uuid.UUID(new_id)).all()
    assert {n.name for n in new_nodes} == {"Alice", "Bob"}
    # originals untouched
    assert s.query(Node).filter(Node.brain_id == _uuid.UUID(src_id)).count() == 2
    s.close()
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_copy_deep_copies_full_graph_with_remapped_fks(client_db, monkeypatch):
    """The FK-remapping meat: sources/nodes/edges/claims(+self-referential contradicts)/chunks/
    pages/page-links must all be duplicated under the new brain id, every intra-brain FK pointing at
    the NEW rows (never leaking a source-brain id), and the originals untouched."""
    from stoa.api import deps
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    from stoa.models import (Identity as IdentityRow, Brain, Source, Node, Edge, Claim, Chunk,
                             Page, PageLink)
    import uuid as _uuid
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit()
    src = Brain(name="orig", description="d", conventions="conv", owner_id=me.id); s.add(src); s.commit()
    bid0 = src.id
    src1 = Source(brain_id=bid0, title="S1", storage_uri="file:///raw/s1", content_type="email")
    src2 = Source(brain_id=bid0, title="S2", storage_uri="file:///raw/s2"); s.add_all([src1, src2]); s.commit()
    alice = Node(brain_id=bid0, name="Alice", type="entity")
    bob = Node(brain_id=bid0, name="Bob", type="entity"); s.add_all([alice, bob]); s.commit()
    edge = Edge(brain_id=bid0, src_node_id=alice.id, dst_node_id=bob.id, relation="knows",
                weight=2.0, source_id=src1.id); s.add(edge); s.commit()
    c1 = Claim(brain_id=bid0, node_id=alice.id, source_id=src1.id, text="A lives in NYC")
    s.add(c1); s.commit()
    c2 = Claim(brain_id=bid0, node_id=alice.id, source_id=src2.id, text="A lives in LA",
               status="active", contradicts=c1.id); s.add(c2); s.commit()
    ch = Chunk(brain_id=bid0, source_id=src1.id, text="chunk text", ordinal=0,
               embed_text="ctx chunk text", context="ctx"); s.add(ch); s.commit()
    p1 = Page(brain_id=bid0, path="entities/alice.md", kind="entity", body="# Alice")
    p2 = Page(brain_id=bid0, path="entities/bob.md", kind="entity", body="# Bob"); s.add_all([p1, p2]); s.commit()
    pl = PageLink(brain_id=bid0, src_page_id=p1.id, target_path="entities/bob.md",
                  resolved_page_id=p2.id); s.add(pl); s.commit()
    src_id = str(bid0); s.close()

    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", source="oidc")
    r = client_db.post(f"/brains/{src_id}/copy", json={})   # empty name → "<name> (copy)"
    assert r.status_code == 201, r.text
    new_id = _uuid.UUID(r.json()["id"])
    assert r.json()["name"] == "orig (copy)"
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)

    s = client_db._stoa_session_factory()
    # counts duplicated under the new brain
    assert s.query(Source).filter(Source.brain_id == new_id).count() == 2
    assert s.query(Node).filter(Node.brain_id == new_id).count() == 2
    assert s.query(Edge).filter(Edge.brain_id == new_id).count() == 1
    assert s.query(Claim).filter(Claim.brain_id == new_id).count() == 2
    assert s.query(Chunk).filter(Chunk.brain_id == new_id).count() == 1
    assert s.query(Page).filter(Page.brain_id == new_id).count() == 2
    assert s.query(PageLink).filter(PageLink.brain_id == new_id).count() == 1

    ncopy = s.get(Brain, new_id)
    assert ncopy.conventions == "conv" and ncopy.description == "d"

    new_nodes = {n.name: n for n in s.query(Node).filter(Node.brain_id == new_id)}
    new_sources = {so.title: so for so in s.query(Source).filter(Source.brain_id == new_id)}
    # raw bytes shared: storage_uri copied verbatim
    assert new_sources["S1"].storage_uri == "file:///raw/s1"
    assert new_sources["S1"].content_type == "email"

    # edge FKs remapped to the NEW nodes + NEW source (never the source-brain ids)
    ne = s.query(Edge).filter(Edge.brain_id == new_id).one()
    assert ne.src_node_id == new_nodes["Alice"].id and ne.dst_node_id == new_nodes["Bob"].id
    assert ne.source_id == new_sources["S1"].id
    assert ne.relation == "knows" and ne.weight == 2.0

    # claims: node/source FKs remapped, and the self-referential `contradicts` points at the NEW claim
    claims = s.query(Claim).filter(Claim.brain_id == new_id).all()
    by_text = {c.text: c for c in claims}
    assert by_text["A lives in NYC"].node_id == new_nodes["Alice"].id
    assert by_text["A lives in NYC"].source_id == new_sources["S1"].id
    assert by_text["A lives in LA"].contradicts == by_text["A lives in NYC"].id
    assert by_text["A lives in NYC"].contradicts is None

    # chunk source FK remapped
    nc = s.query(Chunk).filter(Chunk.brain_id == new_id).one()
    assert nc.source_id == new_sources["S1"].id and nc.embed_text == "ctx chunk text"

    # page-link src/resolved FKs remapped to the NEW pages
    new_pages = {p.path: p for p in s.query(Page).filter(Page.brain_id == new_id)}
    npl = s.query(PageLink).filter(PageLink.brain_id == new_id).one()
    assert npl.src_page_id == new_pages["entities/alice.md"].id
    assert npl.resolved_page_id == new_pages["entities/bob.md"].id

    # originals untouched: source-brain still has exactly its own rows, none pointing at the copy
    assert s.query(Node).filter(Node.brain_id == bid0).count() == 2
    assert s.query(Claim).filter(Claim.brain_id == bid0).count() == 2
    # no cross-brain id leak: every new-brain FK-bearing row references only new-brain ids
    new_node_ids = {n.id for n in new_nodes.values()}
    new_src_ids = {so.id for so in new_sources.values()}
    assert ne.src_node_id in new_node_ids and ne.source_id in new_src_ids
    s.close()
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_copy_preserves_claim_provenance_supersede_and_valid_time(db_session):
    """Portability: copy_brain must clone ALL portable Claim columns, not silently drop them.
    Regression guard for the data-loss bug where the claim clone omitted Feature-A verbatim-span
    provenance (source_quote + char offsets + the source_verified faithfulness verdict), the chunk_id
    provenance FK, and the older knowledge-decision attribution self-FK superseded_by. Asserts:
      (a) source_quote + quote_start/quote_end + source_verified=False survive verbatim,
      (b) chunk_id is REMAPPED to the COPY's chunk (never the source brain's id, never NULL),
      (c) superseded_by is REMAPPED to the COPY's replacement claim (never the source id / dangling),
      (d) Feature-C valid-time (valid_from/valid_to/valid_precision) survives (already cloned)."""
    from datetime import datetime, timezone
    from stoa.repository_copy import copy_brain
    from stoa.models import Identity as IdentityRow, Brain, Node, Source, Chunk, Claim
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    src = Brain(name="orig", owner_id=me.id); db_session.add(src); db_session.flush()
    node = Node(brain_id=src.id, name="Alice", type="entity")
    source = Source(brain_id=src.id, title="S1", storage_uri="file:///raw/s1")
    db_session.add_all([node, source]); db_session.flush()
    chunk = Chunk(brain_id=src.id, source_id=source.id, text="Alice lives in NYC.", ordinal=0)
    db_session.add(chunk); db_session.flush()
    # (a) verbatim-span provenance + an explicit FALSE faithfulness verdict + chunk_id → the chunk;
    # (d) valid-time. This claim is SUPERSEDED by the replacement below.
    vf = datetime(2020, 1, 1, tzinfo=timezone.utc)
    vt = datetime(2021, 1, 1, tzinfo=timezone.utc)
    c_orig = Claim(brain_id=src.id, node_id=node.id, source_id=source.id, text="A lives in NYC",
                   status="superseded", source_quote="lives in NYC", quote_start=6, quote_end=18,
                   source_verified=False, chunk_id=chunk.id,
                   valid_from=vf, valid_to=vt, valid_precision="year")
    db_session.add(c_orig); db_session.flush()
    c_new = Claim(brain_id=src.id, node_id=node.id, source_id=source.id, text="A lives in LA",
                  status="active")
    db_session.add(c_new); db_session.flush()
    # (c) knowledge-decision attribution: the superseded claim points at its replacement (self-FK)
    c_orig.superseded_by = c_new.id
    db_session.flush()
    src_chunk_id = chunk.id

    new = copy_brain(db_session, src.id, name="copy", owner_id=me.id)
    db_session.flush()
    new_id = new.id

    copied = {c.text: c for c in db_session.query(Claim).filter(Claim.brain_id == new_id)}
    orig_copy = copied["A lives in NYC"]
    new_copy = copied["A lives in LA"]
    # (a) verbatim-span provenance + faithfulness verdict survive
    assert orig_copy.source_quote == "lives in NYC"
    assert orig_copy.quote_start == 6 and orig_copy.quote_end == 18
    assert orig_copy.source_verified is False
    # (b) chunk_id remapped to the COPY's chunk (never the source brain's chunk id, never NULL)
    new_chunk = db_session.query(Chunk).filter(Chunk.brain_id == new_id).one()
    assert orig_copy.chunk_id == new_chunk.id
    assert orig_copy.chunk_id != src_chunk_id
    # (c) superseded_by remapped to the COPY's replacement claim (not the source id, not NULL/dangling)
    assert orig_copy.superseded_by == new_copy.id
    assert orig_copy.superseded_by != c_new.id
    assert orig_copy.status == "superseded"
    # (d) valid-time survives
    assert orig_copy.valid_from == vf and orig_copy.valid_to == vt
    assert orig_copy.valid_precision == "year"


def test_copy_requires_read_access(client_db, monkeypatch):
    # a caller with no access to the source brain gets 404 (can't copy what they can't see)
    from stoa.api import deps
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    from stoa.models import Identity as IdentityRow, Brain
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    other = IdentityRow(subject="oidc|other", email="o@x.io"); s.add(other)
    # Persist the caller (oidc|me) too — a real logged-in user who lacks access to `other`'s brain.
    # current_identity always persists the caller; the override bypasses that, so seed the row to
    # match reality (else the fail-closed guard 401s on an unresolvable identity, not the 404 asserted).
    me = IdentityRow(subject="oidc|me", email="me@x.io"); s.add(me); s.commit()
    brain = Brain(name="theirs", owner_id=other.id); s.add(brain); s.commit()
    bid = str(brain.id); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", source="oidc")
    r = client_db.post(f"/brains/{bid}/copy", json={"name": "stolen"})
    assert r.status_code == 404
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_copy_requires_write_access(client_db, monkeypatch):
    """Copy now requires WRITE — closing the copy-then-export escalation (a mere READER of a shared
    brain could otherwise duplicate it into a brain they OWN, then /export the copy, walking off with
    the whole bundle even though /export is owner-only). The full gate matrix, driven over the REAL
    token path (mint_token + Bearer, oidc mode), mirrors the /export gate tests in test_api_brains.py:

      * read-grantee (real read grant + read PAT)  → 403  (has read, route needs write; they CAN see
                                                            the brain, so it's a scope denial, not 404)
      * write-grantee (write grant + write PAT)    → 201  (a trusted write-collaborator MAY fork)
      * owner (write PAT)                          → 201
      * none-mode (implicit owner)                 → 201  (byte-identical single-user; unchanged)
    """
    from stoa.api import deps
    from stoa.models import Identity as IdentityRow, Brain
    from stoa.repository_auth import add_grant
    from stoa.auth.tokens import mint_token

    def _mint(identity_id, *, scope):
        s = client_db._stoa_session_factory()
        raw, _ = mint_token(s, identity_id, name="tok", scope=scope, brain_scope=None); s.commit()
        s.close()
        return raw

    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|copy-own", email="own@x.io", is_owner=True)
    reader = IdentityRow(subject="oidc|copy-reader", email="rdr@x.io", is_owner=False)
    writer = IdentityRow(subject="oidc|copy-writer", email="wtr@x.io", is_owner=False)
    s.add_all([owner, reader, writer]); s.commit()
    brain = Brain(name="shared", owner_id=owner.id); s.add(brain); s.commit()
    add_grant(s, brain.id, reader.id, "read")
    add_grant(s, brain.id, writer.id, "write"); s.commit()
    bid = str(brain.id)
    owner_id, reader_id, writer_id = owner.id, reader.id, writer.id
    s.close()

    # read-grantee: real read grant + read PAT → 403 (can see the brain, but copy needs write)
    r = client_db.post(f"/brains/{bid}/copy", json={"name": "stolen"},
                       headers={"Authorization": f"Bearer {_mint(reader_id, scope='read')}"})
    assert r.status_code == 403, f"read-grantee copied a shared brain: {r.status_code} {r.text!r}"

    # write-grantee: a trusted write-collaborator may fork → 201
    r = client_db.post(f"/brains/{bid}/copy", json={"name": "fork-by-writer"},
                       headers={"Authorization": f"Bearer {_mint(writer_id, scope='write')}"})
    assert r.status_code == 201, f"write-grantee must be able to fork: {r.status_code} {r.text!r}"

    # owner: write PAT → 201
    r = client_db.post(f"/brains/{bid}/copy", json={"name": "fork-by-owner"},
                       headers={"Authorization": f"Bearer {_mint(owner_id, scope='write')}"})
    assert r.status_code == 201, f"owner must be able to copy: {r.status_code} {r.text!r}"

    # none-mode: the implicit owner owns the NULL-owner brains → byte-identical single-user (201).
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    solo = client_db.post("/brains", json={"name": "Solo"}).json()["id"]
    r = client_db.post(f"/brains/{solo}/copy", json={})
    assert r.status_code == 201, f"none-mode copy must be unchanged (201): {r.status_code} {r.text!r}"


def test_copy_preserves_none_fks(db_session):
    # None-safe branches: claim/edge with source_id=None, and a dangling PageLink (resolved=None) —
    # the COMMON case in a real brain. Copy them directly (unit test) and assert None survives.
    from stoa.repository_copy import copy_brain
    from stoa.models import Identity as IdentityRow, Brain, Node, Edge, Claim, Page, PageLink
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True)
    db_session.add(me); db_session.flush()
    src = Brain(name="orig", owner_id=me.id); db_session.add(src); db_session.flush()
    n1 = Node(brain_id=src.id, name="Alice", type="entity")
    n2 = Node(brain_id=src.id, name="Bob", type="entity")
    db_session.add_all([n1, n2]); db_session.flush()
    # edge + claim with NO source (source_id None)
    db_session.add(Edge(brain_id=src.id, src_node_id=n1.id, dst_node_id=n2.id,
                        relation="knows", source_id=None))
    db_session.add(Claim(brain_id=src.id, node_id=n1.id, text="sourceless claim", source_id=None))
    # a page + a DANGLING pagelink (target not resolved)
    pg = Page(brain_id=src.id, path="entities/alice.md", kind="entity", body="x")
    db_session.add(pg); db_session.flush()
    db_session.add(PageLink(brain_id=src.id, src_page_id=pg.id,
                            target_path="entities/nobody.md", resolved_page_id=None))
    db_session.flush()

    new = copy_brain(db_session, src.id, name="copy", owner_id=me.id)
    db_session.flush()
    new_id = new.id
    # the copied edge/claim keep source_id None; the copied pagelink keeps resolved_page_id None
    ne = db_session.query(Edge).filter(Edge.brain_id == new_id).one()
    assert ne.source_id is None and ne.src_node_id != n1.id  # remapped node, None source preserved
    nc = db_session.query(Claim).filter(Claim.brain_id == new_id).one()
    assert nc.source_id is None and nc.text == "sourceless claim"
    npl = db_session.query(PageLink).filter(PageLink.brain_id == new_id).one()
    assert npl.resolved_page_id is None and npl.target_path == "entities/nobody.md"
    assert npl.src_page_id != pg.id  # remapped to the new page
