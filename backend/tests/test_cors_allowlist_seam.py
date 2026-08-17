"""The generic, config-driven cross-origin allowlist seam (STOA_CORS_ALLOWED_ORIGINS).

Off by default → byte-identical to today's behavior (same-origin only when auth is on, "*" without
credentials in none-mode). When set to a comma-separated list of EXACT origins, the engine reflects
ONLY those origins WITH credentials. A literal "*" from config is deliberately NOT honored (only
none-mode opens CORS), so this can only ever ADD explicit, credentialed origins — never widen to all.

This is a location-agnostic engine seam: any trusted first-party web app on a different origin can be
allowed to reach a stoa engine from the browser (e.g. a hosted control-UI reaching a stoa on the user's
own machine — the "list/link, never serve/read" pattern). No product/deployment name appears here."""
from fastapi.testclient import TestClient

import stoa.api.app as appmod
from stoa.config import Settings


def test_cors_allowed_origins_defaults_empty_byte_identical():
    # Unset → empty string → today's behavior is byte-identical (no cross-origin allowlist).
    assert Settings().cors_allowed_origins == ""


def test_cors_allowed_origins_reads_env(monkeypatch):
    monkeypatch.setenv("STOA_CORS_ALLOWED_ORIGINS", "https://portal.example, https://p2.example")
    assert Settings().cors_allowed_origins == "https://portal.example, https://p2.example"


# --- Behavioral half: the allowlist wired into create_app's CORSMiddleware --------------------------


def _oidc_settings(**overrides) -> Settings:
    """A minimal but VALID oidc config so create_app()'s fail-closed validate_auth_config boots (a bare
    Settings(auth_mode="oidc") is rejected — no session secret / issuer / https redirect). Mirrors the
    oidc app in test_security_headers. Overrides layer on top (e.g. cors_allowed_origins=...)."""
    base = dict(
        auth_mode="oidc",
        auth_session_secret="x" * 40,
        auth_oidc_issuer="https://cognito-idp.us-west-2.amazonaws.com/us-west-2_mJcA5sHgc",
        auth_oidc_client_id="testclient",
        auth_oidc_redirect_url="https://example.cloudfront.net/api/auth/callback",
    )
    base.update(overrides)
    return Settings(**base)


def _client(**overrides) -> TestClient:
    # No context manager on purpose: CORS is configured at create_app() time and a preflight is answered
    # by the middleware WITHOUT routing, so this avoids the DB-touching lifespan (mirrors the api_client
    # fixture + the security-headers tests). create_app() itself does no DB I/O.
    return TestClient(appmod.create_app(settings=_oidc_settings(**overrides)))


def _client_none(**overrides) -> TestClient:
    # none-mode app (auth off): the base allowlist is ["*"] (open CORS, NO credentials). Used to prove a
    # config allowlist can NEVER flip credentials on in none-mode (you can't pair credentials + wildcard).
    return TestClient(appmod.create_app(settings=Settings(auth_mode="none", **overrides)))


def _preflight(client, origin):
    return client.options("/api/settings", headers={
        "Origin": origin,
        "Access-Control-Request-Method": "GET",
    })


def test_unset_is_byte_identical_no_reflect():
    # auth on + no allowlist → a foreign origin is NOT reflected (same-origin only) and no dangling
    # allow-credentials rides the response.
    c = _client()
    r = _preflight(c, "https://portal.example")
    assert r.headers.get("access-control-allow-origin") in (None, "")
    assert r.headers.get("access-control-allow-credentials") != "true"


def test_explicit_origin_is_reflected_with_credentials():
    c = _client(cors_allowed_origins="https://portal.example")
    allowed = _preflight(c, "https://portal.example")
    assert allowed.headers.get("access-control-allow-origin") == "https://portal.example"
    assert allowed.headers.get("access-control-allow-credentials") == "true"
    # a DIFFERENT origin is NOT allowed (exact match, no wildcard reflection)
    denied = _preflight(c, "https://evil.example")
    assert denied.headers.get("access-control-allow-origin") in (None, "")


def test_literal_star_in_config_is_not_honored():
    # "*" via config must NOT open CORS (only none-mode does); it's treated as a (non-matching) literal.
    c = _client(cors_allowed_origins="*")
    r = _preflight(c, "https://anything.example")
    assert r.headers.get("access-control-allow-origin") in (None, "")
    assert r.headers.get("access-control-allow-credentials") != "true"


def test_subdomain_scheme_and_null_origin_are_not_reflected():
    # Exact-origin only: a subdomain, a suffix-spoof, the "null" origin, and a scheme mismatch are all
    # rejected — never reflected — even with a valid allowlist present.
    c = _client(cors_allowed_origins="https://portal.example")
    for bad in ("https://evil.portal.example", "https://portal.example.evil.com", "null",
                "http://portal.example"):
        r = _preflight(c, bad)
        assert r.headers.get("access-control-allow-origin") in (None, ""), bad


def test_multiple_explicit_origins_each_reflected_exactly():
    # A comma-separated allowlist admits each listed origin exactly, with credentials.
    c = _client(cors_allowed_origins="https://portal.example, https://p2.example")
    for good in ("https://portal.example", "https://p2.example"):
        r = _preflight(c, good)
        assert r.headers.get("access-control-allow-origin") == good, good
        assert r.headers.get("access-control-allow-credentials") == "true", good


# --- RED-TEAM (Task 15): the CORS allowlist beyond the happy path ------------------------------------
# The exact-origin + credentials-only-with-an-explicit-allowlist rules must survive every spoof shape and
# every deployment mode. Each case is teeth-provable (loosen the guard → it flips RED).


def test_case_variant_trailing_slash_and_port_spoofs_not_reflected():
    # Exact string match (Starlette compares the Origin against a set): an upper-cased host, a trailing
    # slash (not a valid origin), and a port that the allowlist did not name are ALL rejected — the
    # `access-control-allow-origin` header is WITHHELD, so no browser will complete a credentialed request
    # from these origins (a dangling allow-credentials:true with NO matching allow-origin is inert). An
    # attacker crafting the Origin byte-by-byte can send any of these; none gets a matching allow-origin.
    c = _client(cors_allowed_origins="https://portal.example")
    for bad in ("https://PORTAL.EXAMPLE", "https://portal.example/", "https://portal.example:8443",
                "https://portal.example:443", "HTTPS://portal.example"):
        r = _preflight(c, bad)
        assert r.headers.get("access-control-allow-origin") in (None, ""), bad


def test_whitespace_and_empty_entries_never_create_a_matchable_blank_origin():
    # A config value peppered with blanks/empty commas must yield EXACTLY the real origins — never an
    # empty-string entry (which would MATCH a header-less/blank Origin and reflect "" as an allowed origin,
    # a real hole). We assert the origin-reflection invariant (the load-bearing one): the good origin is
    # reflected with credentials; a blank Origin is NOT reflected as an allowed origin; a bogus one denied.
    c = _client(cors_allowed_origins="  ,https://portal.example ,, ")
    good = _preflight(c, "https://portal.example")
    assert good.headers.get("access-control-allow-origin") == "https://portal.example"
    assert good.headers.get("access-control-allow-credentials") == "true"
    # An empty Origin is never reflected as an allowed origin (the blank entries were stripped, not admitted).
    blank = c.options("/api/settings", headers={"Origin": "", "Access-Control-Request-Method": "GET"})
    assert blank.headers.get("access-control-allow-origin") in (None, "")
    # And a bogus origin is still denied — proving the parse produced ONLY the one intended origin.
    assert _preflight(c, "https://evil.example").headers.get("access-control-allow-origin") in (None, "")


def test_none_mode_config_allowlist_cannot_flip_credentials_on():
    # THE none-mode teeth: none-mode base is ["*"] (open, credential-LESS). Adding an explicit config
    # origin must NOT turn credentials on — the CORS spec forbids credentials with a wildcard origin, and
    # Starlette would otherwise start reflecting the caller's origin + allow-credentials:true (a silent
    # behavior change + a credential-bearing open CORS). The `"*" not in _cors_origins` guard blocks it.
    c = _client_none(cors_allowed_origins="https://portal.example")
    for origin in ("https://portal.example", "https://anything.example"):
        r = _preflight(c, origin)
        assert r.headers.get("access-control-allow-credentials") != "true", origin


def test_engine_csp_connect_src_is_self_no_localhost_reach_from_a_script():
    # CSP HALF of the "a hosted surface reaches localhost" story. The engine's auth-mode CSP
    # pins connect-src to 'self'. When a first-party surface is served under this CSP, a
    # SCRIPT INJECTION on that surface CANNOT fetch the user's local engine (localhost is cross-origin →
    # blocked) — the "a script can't silently read the local engine" invariant HOLDS by construction.
    # The SAME rule blocks the LEGITIMATE connectLocal probe, so enabling client-side local-connect on a
    # hosted surface is a DELIBERATE, surface-scoped connect-src widening — an intentional call, NOT a
    # silent default (widening the shared engine CSP here would also weaken the PUBLIC OSS app). This test
    # locks the current secure posture so any future loosening is intentional + reviewed.
    csp = appmod._build_csp()
    assert "connect-src 'self'" in csp
    assert "localhost" not in csp and "127.0.0.1" not in csp
    assert "script-src 'self'" in csp and "'unsafe-eval'" not in csp
