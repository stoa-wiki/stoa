"""A too-long token name must return 422 (clean validation error), never 500.

The DB column `ApiToken.name` is `String(120)`. Before the fix, `TokenIn.name` / `TokenPatchIn.name`
had no `max_length`, so an authenticated caller minting/renaming THEIR OWN token with a >120-char
name flushed an over-length value → psycopg `DataError` → an unhandled HTTP 500 (only `ProviderError`
is caught). Self-inflicted (no cross-tenant/escalation impact) but it violates the "meaningful failure
message, no bare 500 at a boundary" resiliency rule. Fix: `Field(..., max_length=120)` on both models
so Pydantic rejects it at the request boundary with a clean 422 BEFORE any DB write.
"""


def _login(client_db, monkeypatch):
    from stoa.api import deps
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    from stoa.models import Identity as IdentityRow
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    s = client_db._stoa_session_factory()
    me = IdentityRow(subject="oidc|me", email="me@x.io", is_owner=True); s.add(me); s.commit(); s.close()
    client_db._stoa_app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|me", email="me@x.io", source="oidc")


def _logout(client_db, monkeypatch):
    from stoa.api import deps
    from stoa.auth.deps import current_identity
    client_db._stoa_app.dependency_overrides.pop(current_identity, None)
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)


def test_mint_token_overlong_name_is_422_not_500(client_db, monkeypatch):
    _login(client_db, monkeypatch)
    try:
        # 121 chars — one over the String(120) DB column.
        r = client_db.post("/auth/tokens", json={"name": "x" * 121, "scope": "read"})
        assert r.status_code == 422, f"expected 422 (clean validation), got {r.status_code}: {r.text}"
    finally:
        _logout(client_db, monkeypatch)


def test_mint_token_120_char_name_is_accepted(client_db, monkeypatch):
    # The exact boundary (120) must still succeed — the fix bounds at the column width, not below it.
    _login(client_db, monkeypatch)
    try:
        r = client_db.post("/auth/tokens", json={"name": "x" * 120, "scope": "read"})
        assert r.status_code == 201, f"120-char name should be accepted, got {r.status_code}: {r.text}"
    finally:
        _logout(client_db, monkeypatch)


def test_rename_token_overlong_name_is_422_not_500(client_db, monkeypatch):
    _login(client_db, monkeypatch)
    try:
        tid = client_db.post("/auth/tokens", json={"name": "ok", "scope": "read"}).json()["id"]
        r = client_db.patch(f"/auth/tokens/{tid}", json={"name": "y" * 121})
        assert r.status_code == 422, f"expected 422 (clean validation), got {r.status_code}: {r.text}"
    finally:
        _logout(client_db, monkeypatch)
