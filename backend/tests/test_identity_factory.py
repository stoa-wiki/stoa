"""1f: an injectable make_identity_row factory (used at BOTH bootstrap construction sites) lets the
overlay stamp tenant_id; default = today's construction. Plus brains/identities carry an inert
nullable tenant_id (NULL in OSS → byte-identical). NO RLS policy is EVER placed on these tables
(Tier-1/2 invariant) — that's enforced elsewhere; here we just add the inert column + the factory."""
import uuid

from stoa.auth import bootstrap
from stoa.models import Base


def test_brains_and_identities_have_inert_tenant_id_column():
    assert "tenant_id" in {c.name for c in Base.metadata.tables["brains"].columns}
    assert "tenant_id" in {c.name for c in Base.metadata.tables["identities"].columns}


def test_brains_and_identities_tenant_id_is_nullable_and_indexed():
    # Inert seam: nullable (NULL in OSS → byte-identical) and indexed (the overlay lists a tenant's
    # brains cheaply). Mirrors the 0024 content-table column shape.
    for tbl in ("brains", "identities"):
        col = Base.metadata.tables[tbl].c.get("tenant_id")
        assert col is not None
        assert col.nullable is True, f"{tbl}.tenant_id must be nullable"
        assert col.index is True, f"{tbl}.tenant_id must be indexed"


def test_make_identity_row_default_matches_today():
    row = bootstrap.make_identity_row(subject="s", email="e@x", display_name="D", is_owner=True)
    assert row.subject == "s" and row.email == "e@x" and row.display_name == "D" and row.is_owner is True
    assert getattr(row, "tenant_id", None) is None  # inert in OSS


def test_identity_row_factory_is_overridable():
    tid = uuid.uuid4()
    original = bootstrap._identity_row_factory
    try:
        bootstrap.set_identity_row_factory(
            lambda **kw: bootstrap._default_identity_row(**{**kw, "tenant_id": tid}))
        row = bootstrap.make_identity_row(subject="s", email="e@x", display_name="D", is_owner=False)
        assert row.tenant_id == tid
    finally:
        bootstrap._identity_row_factory = original
