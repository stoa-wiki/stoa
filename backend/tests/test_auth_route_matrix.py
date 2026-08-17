import pytest
from stoa.api import deps
from stoa.auth.deps import current_identity
from stoa.auth.identity import Identity


# (method, url-template) for every {brain_id} route converted to the access gate. A caller with NO access
# to the brain must get 404 (indistinguishable from missing) for BOTH reads and writes — grant_role
# returns None, which trips the 404 branch of require_brain before the write/403 branch.
READ_ROUTES = [
    ("GET", "/brains/{bid}"),
    ("GET", "/brains/{bid}/models"),
    ("GET", "/brains/{bid}/pages"),
    ("GET", "/brains/{bid}/pages/by-path?path=x.md"),
    ("GET", "/brains/{bid}/log"),
    ("GET", "/brains/{bid}/ingest-jobs"),
    ("GET", "/brains/{bid}/awaiting-review"),
    ("GET", "/brains/{bid}/concepts"),   # concepts gallery
    ("GET", "/brains/{bid}/graph"),      # interactive graph
]
WRITE_ROUTES = [
    ("POST", "/brains/{bid}/rebuild"),
    ("POST", "/brains/{bid}/reembed"),
    ("PUT", "/brains/{bid}/models"),
    ("POST", "/brains/{bid}/ingest-jobs/clear"),
    ("POST", "/brains/{bid}/maintenance"),
    # /copy is a WRITE route (was require_brain("read") — tightened to close the copy-then-export
    # escalation: a mere reader could fork a shared brain into one they own, then /export it). A
    # write-collaborator/owner may still fork; a read-grantee is 403'd here (they CAN see the brain,
    # so it's a scope denial, not 404). The full read→403 / write→201 / owner→201 / none→201 matrix
    # lives in test_auth_brain_copy.py::test_copy_requires_write_access.
    ("POST", "/brains/{bid}/copy"),
]
# OWNER-ONLY routes (require_brain_owner): a NO-access caller still gets 404 (authorize_brain fires
# first), but a caller WITH access who is NOT the owner — read-grantee OR write-grantee — gets 403
# (they can SEE the brain, so it's an ownership denial, not existence-hiding). /export hands over the
# ENTIRE portable bundle, so a mere reader/writer of a SHARED brain must not walk off with it.
OWNER_ROUTES = [
    ("POST", "/brains/{bid}/export"),
]


@pytest.fixture()
def foreign_brain(client_db, monkeypatch):
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    from stoa.models import Identity as IdentityRow, Brain
    s = client_db._stoa_session_factory()
    other = IdentityRow(subject="oidc|other", email="o@x.io"); s.add(other)
    # Persist the caller (oidc|me) too: a real logged-in user who lacks access. current_identity
    # always persists the caller; the override below bypasses that, so seed the row to match reality
    # (else the fail-closed guard 401s on an unresolvable identity instead of the 404 we assert).
    me = IdentityRow(subject="oidc|me", email="me@x.io"); s.add(me); s.commit()
    brain = Brain(name="theirs", owner_id=other.id); s.add(brain); s.commit()
    bid = str(brain.id); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", source="oidc")
    yield bid
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


@pytest.mark.parametrize("method,tmpl", READ_ROUTES + WRITE_ROUTES + OWNER_ROUTES)
def test_foreign_brain_routes_404(client_db, foreign_brain, method, tmpl):
    url = tmpl.format(bid=foreign_brain)
    r = client_db.request(method, url, json={"embed_model_id": "x", "kind": "lint",
                                             "overrides": {}})
    assert r.status_code == 404  # no access ⇒ indistinguishable from missing


@pytest.fixture()
def read_granted_brain(client_db, monkeypatch):
    # Foreign caller has a READ grant on the brain (not owner, not write) — so they CAN see it,
    # which is what distinguishes the 403-on-write case below from the 404-no-access case above.
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    from stoa.models import Identity as IdentityRow, Brain, BrainGrant
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject="oidc|owner", email="ow@x.io", is_owner=True)
    me = IdentityRow(subject="oidc|me", email="me@x.io")
    s.add_all([owner, me]); s.commit()
    brain = Brain(name="shared", owner_id=owner.id); s.add(brain); s.commit()
    s.add(BrainGrant(brain_id=brain.id, identity_id=me.id, role="read")); s.commit()
    bid = str(brain.id); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", source="oidc")
    yield bid
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


@pytest.mark.parametrize("method,tmpl", WRITE_ROUTES)
def test_read_grantee_blocked_from_write_routes(client_db, read_granted_brain, method, tmpl):
    url = tmpl.format(bid=read_granted_brain)
    r = client_db.request(method, url, json={"embed_model_id": "x", "kind": "lint",
                                             "overrides": {}})
    assert r.status_code == 403  # has read, route needs write → forbidden (not 404: they CAN see it)


@pytest.mark.parametrize("method,tmpl", READ_ROUTES)
def test_read_grantee_allowed_on_read_routes(client_db, read_granted_brain, method, tmpl):
    url = tmpl.format(bid=read_granted_brain)
    r = client_db.request(method, url)
    # A read-grantee on a read route is allowed THROUGH authz: outcome is decided by the body/data
    # (200 ok, 404 no such sub-resource, 422 bad params) — never a 403 (authz denied), a 401 (auth
    # failed), or a 500 (crash). Tighter than `!= 403`: this also catches an accidental 401/500.
    assert r.status_code in (200, 404, 422), f"{method} {url} -> {r.status_code}"


@pytest.mark.parametrize("method,tmpl", OWNER_ROUTES)
def test_read_grantee_blocked_from_owner_routes(client_db, read_granted_brain, method, tmpl):
    # A read-grantee CAN see the brain but does NOT own it → 403 on an owner-only route (NOT 404: they
    # have access, so existence-hiding is moot). This is the /export tightening: a mere reader of a
    # SHARED brain cannot walk off with the whole portable bundle.
    url = tmpl.format(bid=read_granted_brain)
    r = client_db.request(method, url)
    assert r.status_code == 403, f"{method} {url} -> {r.status_code} (read-grantee must be owner-403'd)"
