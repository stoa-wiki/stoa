"""The JSON-LD / RDF export: export-only, owner-gated.

A JSON-LD serializer OVER the existing graph: each node's canonical entity-type maps to its
`schema_org_type` (→ a schema.org term), falling back to a stoa-namespace term when unmapped. Edges
ride as relationship predicates. It is a MAPPING over data F already gives us — stoa never adopts
RDF/OWL/SPARQL internally. Clean precisely because F gives consistent canonical types.

Two halves:
  * the pure serializer `stoa.bundle.rdf.graph_to_jsonld` (db_session) — mapping correctness;
  * the export FORMAT option on POST /brains/{id}/export (client_db) — owner-gated (a read-grantee
    is 403'd, consistent with owner-only export).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from stoa.bundle.rdf import graph_to_jsonld
from stoa.models import Claim, Edge, Node, Source
from stoa.repository import create_brain
from stoa.vocab_models import STATUS_APPROVED, STATUS_MERGED, STATUS_SEED, EntityType, RelationType


def _etype(session, brain_id, label, **kw):
    et = EntityType(brain_id=brain_id, canonical_label=label, **kw)
    session.add(et); session.flush()
    return et


def _rtype(session, brain_id, label, **kw):
    rt = RelationType(brain_id=brain_id, canonical_label=label, **kw)
    session.add(rt); session.flush()
    return rt


def _node(session, brain_id, name, *, type_="entity", canonical_type_id=None):
    n = Node(brain_id=brain_id, name=name, type=type_, canonical_type_id=canonical_type_id)
    session.add(n); session.flush()
    return n


def _source(session, brain_id, title, *, description=""):
    s = Source(brain_id=brain_id, title=title, description=description, storage_uri="file://raw/x")
    session.add(s); session.flush()
    return s


def _claim(session, brain_id, node, text, *, source=None, superseded_by=None,
           superseded_at=None, status="active", contradicts=None):
    c = Claim(brain_id=brain_id, node_id=node.id, text=text, status=status,
              source_id=(source.id if source else None),
              superseded_by=(superseded_by.id if superseded_by else None),
              superseded_at=superseded_at,
              contradicts=(contradicts.id if contradicts else None))
    session.add(c); session.flush()
    return c


def _by_id(doc, node_id):
    want = f"stoa:node/{node_id}"
    return next(o for o in doc["@graph"] if o["@id"] == want)


def _res(doc, iri):
    """The @graph resource with this exact @id."""
    return next(o for o in doc["@graph"] if o["@id"] == iri)


def test_jsonld_context_and_graph_shape(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    _node(db_session, b.id, "Alice")
    doc = graph_to_jsonld(db_session, b.id)
    assert "@context" in doc and "@graph" in doc
    assert doc["@context"]["schema"] == "https://schema.org/"
    assert "stoa" in doc["@context"]
    assert isinstance(doc["@graph"], list)


def test_jsonld_maps_canonical_type_to_schema_org(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    person = _etype(db_session, b.id, "Person", status=STATUS_SEED, schema_org_type="Person")
    alice = _node(db_session, b.id, "Alice", type_="person", canonical_type_id=person.id)
    doc = graph_to_jsonld(db_session, b.id)
    obj = _by_id(doc, alice.id)
    assert obj["@type"] == "schema:Person"          # canonical type → schema.org term
    assert obj["schema:name"] == "Alice"


def test_jsonld_falls_back_to_stoa_namespace_when_unmapped(db_session):
    """A canonical type with NO schema_org_type falls back to a stoa-namespace term; a node with NO
    canonical type at all falls back to the raw type in the stoa namespace."""
    b = create_brain(db_session, name="B"); db_session.flush()
    vuln = _etype(db_session, b.id, "Vulnerability", status=STATUS_APPROVED, schema_org_type=None)
    cve = _node(db_session, b.id, "CVE-2026-1", type_="vulnerability", canonical_type_id=vuln.id)
    legacy = _node(db_session, b.id, "Legacy", type_="widget")   # no canonical FK

    doc = graph_to_jsonld(db_session, b.id)
    assert _by_id(doc, cve.id)["@type"] == "stoa:Vulnerability"
    assert _by_id(doc, legacy.id)["@type"] == "stoa:widget"       # falls back to the raw type


def test_jsonld_resolves_merged_type_to_survivor_schema(db_session):
    """A node whose canonical type was MERGED into a survivor is typed by the SURVIVOR's schema.org
    mapping (JSON-LD resolves through the merged_into_id alias chain)."""
    b = create_brain(db_session, name="B"); db_session.flush()
    person = _etype(db_session, b.id, "Person", status=STATUS_SEED, schema_org_type="Person")
    individual = _etype(db_session, b.id, "Individual", status=STATUS_MERGED,
                        merged_into_id=person.id, schema_org_type=None)
    # a node still pointing at the merged loser
    n = _node(db_session, b.id, "Bob", type_="individual", canonical_type_id=individual.id)
    doc = graph_to_jsonld(db_session, b.id)
    assert _by_id(doc, n.id)["@type"] == "schema:Person"   # resolved to the survivor's schema term


def test_jsonld_emits_edges_as_relationships(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    person = _etype(db_session, b.id, "Person", status=STATUS_SEED, schema_org_type="Person")
    org = _etype(db_session, b.id, "Organization", status=STATUS_SEED, schema_org_type="Organization")
    works = _rtype(db_session, b.id, "works at", status=STATUS_APPROVED,
                   schema_org_type="worksFor")
    alice = _node(db_session, b.id, "Alice", type_="person", canonical_type_id=person.id)
    acme = _node(db_session, b.id, "Acme", type_="org", canonical_type_id=org.id)
    e = Edge(brain_id=b.id, src_node_id=alice.id, dst_node_id=acme.id, relation="works_at",
             canonical_relation_id=works.id)
    db_session.add(e); db_session.flush()

    doc = graph_to_jsonld(db_session, b.id)
    subj = _by_id(doc, alice.id)
    assert "schema:worksFor" in subj, f"the edge predicate is missing: {subj}"
    targets = [ref["@id"] for ref in subj["schema:worksFor"]]
    assert f"stoa:node/{acme.id}" in targets


def test_jsonld_edge_predicate_falls_back_for_unmapped_relation(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    rel = _rtype(db_session, b.id, "depends on", status=STATUS_APPROVED, schema_org_type=None)
    a = _node(db_session, b.id, "A"); c = _node(db_session, b.id, "C")
    e = Edge(brain_id=b.id, src_node_id=a.id, dst_node_id=c.id, relation="depends_on",
             canonical_relation_id=rel.id)
    db_session.add(e); db_session.flush()
    doc = graph_to_jsonld(db_session, b.id)
    subj = _by_id(doc, a.id)
    # the unmapped relation is a stoa-namespace predicate (localname sanitized from the canonical label)
    assert "stoa:depends_on" in subj, f"expected a stoa: predicate, got {list(subj)}"


def test_jsonld_sanitizes_crafted_schema_org_type(db_session):
    """A crafted schema_org_type with odd (non-alphanumeric) characters must NOT reach the
    JSON-LD @type verbatim — it falls back to the stoa namespace (the localname of the canonical label)."""
    b = create_brain(db_session, name="B"); db_session.flush()
    evil = _etype(db_session, b.id, "Weapon", status=STATUS_APPROVED,
                  schema_org_type='Person" foo="http://evil')   # not a valid schema.org localname
    n = _node(db_session, b.id, "X", type_="weapon", canonical_type_id=evil.id)
    doc = graph_to_jsonld(db_session, b.id)
    t = _by_id(doc, n.id)["@type"]
    assert t == "stoa:Weapon", f"a crafted schema_org_type must fall back to stoa, got {t!r}"


# ── claims: statements carrying provenance + supersession ───────────────────────────────────────
def test_jsonld_emits_claim_with_provenance(db_session):
    """A claim is a typed statement (schema:Claim) about its entity (schema:about), and its provenance
    — the source it was extracted from — travels as schema:isBasedOn to a source resource that is
    itself present in the graph (so the reference resolves within the document)."""
    b = create_brain(db_session, name="B"); db_session.flush()
    alice = _node(db_session, b.id, "Alice")
    src = _source(db_session, b.id, "Interview.txt", description="A 2020 interview")
    c = _claim(db_session, b.id, alice, "Joined Acme in 2020", source=src)

    doc = graph_to_jsonld(db_session, b.id)
    claim = _res(doc, f"stoa:claim/{c.id}")
    assert claim["@type"] == "schema:Claim"
    assert claim["schema:text"] == "Joined Acme in 2020"
    assert claim["schema:about"] == {"@id": f"stoa:node/{alice.id}"}
    assert claim["schema:isBasedOn"] == {"@id": f"stoa:source/{src.id}"}
    # the source itself is a resolvable resource
    source_res = _res(doc, f"stoa:source/{src.id}")
    assert source_res["@type"] == "schema:CreativeWork"
    assert source_res["schema:name"] == "Interview.txt"


def test_jsonld_preserves_claim_supersession(db_session):
    """A superseded claim links to the claim that replaced it via the W3C Dublin Core term
    dcterms:isReplacedBy (the knowledge-decision link); the superseding claim carries no such link."""
    b = create_brain(db_session, name="B"); db_session.flush()
    n = _node(db_session, b.id, "Widget")
    newer = _claim(db_session, b.id, n, "Widget costs $12")
    older = _claim(db_session, b.id, n, "Widget costs $10", superseded_by=newer, status="superseded",
                   superseded_at=datetime(2026, 1, 1, tzinfo=timezone.utc))

    doc = graph_to_jsonld(db_session, b.id)
    assert doc["@context"]["dcterms"] == "http://purl.org/dc/terms/"
    old_res = _res(doc, f"stoa:claim/{older.id}")
    assert old_res["dcterms:isReplacedBy"] == {"@id": f"stoa:claim/{newer.id}"}
    assert old_res["stoa:status"] == "superseded"
    assert "dcterms:isReplacedBy" not in _res(doc, f"stoa:claim/{newer.id}")


def test_jsonld_claim_omits_absent_provenance_and_supersession(db_session):
    """A bare claim (no source, not superseded) carries only its text + subject — the optional
    provenance/supersession predicates are omitted rather than emitted as null."""
    b = create_brain(db_session, name="B"); db_session.flush()
    n = _node(db_session, b.id, "Solo")
    c = _claim(db_session, b.id, n, "A bare claim")

    doc = graph_to_jsonld(db_session, b.id)
    res = _res(doc, f"stoa:claim/{c.id}")
    assert res["schema:text"] == "A bare claim"
    assert res["schema:about"] == {"@id": f"stoa:node/{n.id}"}
    assert "schema:isBasedOn" not in res
    assert "dcterms:isReplacedBy" not in res


# ── the export FORMAT option (owner-gated) ────────────────────────────────────────────────────────
def _oidc(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)


def _none(monkeypatch):
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def _mk_identity(client_db, subject, *, is_owner=False):
    from stoa.models import Identity as IdentityRow
    s = client_db._stoa_session_factory()
    who = IdentityRow(subject=subject, email=f"{subject}@x.io", is_owner=is_owner)
    s.add(who); s.commit(); ident_id = who.id; s.close()
    return ident_id


def _mk_brain(client_db, *, owner_id, name="research"):
    from stoa.models import Brain
    s = client_db._stoa_session_factory()
    b = Brain(name=name, owner_id=owner_id); s.add(b); s.commit(); bid = str(b.id); s.close()
    return bid


def _token(client_db, identity_id, *, scope):
    from stoa.auth.tokens import mint_token
    s = client_db._stoa_session_factory()
    raw, _ = mint_token(s, identity_id, name="tok", scope=scope, brain_scope=None); s.commit(); s.close()
    return raw


def test_rdf_export_owner_gated_read_grantee_403(client_db, monkeypatch):
    """RDF/JSON-LD export rides the OWNER-gated export path — a mere READ-grantee of a shared brain is
    403'd (consistent with owner-only export; the whole meaning-graph must not walk off with a reader)."""
    from stoa.repository_auth import add_grant
    _oidc(monkeypatch)
    owner = _mk_identity(client_db, "oidc|jsonld-own", is_owner=True)
    reader = _mk_identity(client_db, "oidc|jsonld-reader")
    bid = _mk_brain(client_db, owner_id=owner)
    s = client_db._stoa_session_factory()
    add_grant(s, uuid.UUID(bid), reader, "read"); s.commit(); s.close()

    hdr = {"Authorization": f"Bearer {_token(client_db, reader, scope='read')}"}
    r = client_db.post(f"/brains/{bid}/export?format=jsonld", headers=hdr)
    _none(monkeypatch)
    assert r.status_code == 403, f"read-grantee exported the JSON-LD graph: {r.status_code} {r.text!r}"


def test_rdf_export_returns_jsonld_for_owner(client_db, monkeypatch, tmp_path):
    from stoa.api import deps
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.llm import FakeLLM
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_storage_dep] = lambda: FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])
    try:
        # none-mode: the implicit owner owns the NULL-owner brains → export is byte-identical single-user
        bid = client_db.post("/brains", json={"name": "Solo"}).json()["id"]
        r = client_db.post(f"/brains/{bid}/export?format=jsonld")
        assert r.status_code == 200, r.text
        doc = r.json()
        assert "@context" in doc and "@graph" in doc
        assert doc["@context"]["schema"] == "https://schema.org/"
    finally:
        app.dependency_overrides.pop(deps.get_storage_dep, None)
        app.dependency_overrides.pop(deps.get_llm_dep, None)


def test_export_default_format_still_returns_counts(client_db, tmp_path):
    """The default (no format / format=bundle) export path is UNCHANGED — it still write-throughs the
    bundle and returns the ExportOut counts shape."""
    from stoa.api import deps
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.llm import FakeLLM
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_storage_dep] = lambda: FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])
    try:
        bid = client_db.post("/brains", json={"name": "Solo"}).json()["id"]
        r = client_db.post(f"/brains/{bid}/export")
        assert r.status_code == 200, r.text
        assert "nodes" in r.json() and "entity_pages_written" in r.json()
    finally:
        app.dependency_overrides.pop(deps.get_storage_dep, None)
        app.dependency_overrides.pop(deps.get_llm_dep, None)
