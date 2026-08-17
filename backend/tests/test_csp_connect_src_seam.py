"""The generic, config-driven connect-src widening seam (STOA_CSP_CONNECT_SRC_EXTRA).

Off by default → the auth-mode CSP is BYTE-IDENTICAL to today (the public OSS app is unchanged). When set
to a space- or comma-separated list of origins, those origins are appended to the `connect-src` directive
ONLY — never script-src/default-src/object-src/style-src/img-src/font-src/base-uri/frame-ancestors. So a
first-party web app served by this engine can fetch a DIFFERENT origin from the browser (e.g. a hosted
control-UI probing a co-located engine — the "list/link, never serve/read" pattern) without weakening the
XSS-relevant directives. Location-agnostic engine seam: no product/deployment name appears here; the
origins come from config, never a literal in code.

Security teeth: the default connect-src stays exactly `connect-src 'self'` (locked below), so any future
loosening of the public default is intentional and reviewed; and even WITH the widening a script can only
`connect` to 'self' + the explicit configured origins (never arbitrary hosts), and eval/inline-script
stay forbidden (script-src is untouched)."""
from fastapi.testclient import TestClient

import stoa.api.app as appmod
from stoa.config import Settings

# The exact CSP the balanced auth-mode policy has emitted to date. A drift in ANY byte here (with the seam
# unset) silently weakens the public OSS posture — so we assert it verbatim.
EXPECTED_DEFAULT_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'; object-src 'none'"
)


# --- config half ------------------------------------------------------------------------------------


def test_csp_connect_src_extra_defaults_empty():
    assert Settings().csp_connect_src_extra == ""


def test_csp_connect_src_extra_reads_env(monkeypatch):
    monkeypatch.setenv("STOA_CSP_CONNECT_SRC_EXTRA", "http://localhost:* http://127.0.0.1:*")
    assert Settings().csp_connect_src_extra == "http://localhost:* http://127.0.0.1:*"


# --- _build_csp half: unset = byte-identical; set = connect-src ONLY --------------------------------


def test_build_csp_unset_is_byte_identical():
    # No arg AND empty-string arg both reproduce today's CSP exactly (the teeth locking the default tight).
    assert appmod._build_csp() == EXPECTED_DEFAULT_CSP
    assert appmod._build_csp("") == EXPECTED_DEFAULT_CSP


def _directive(csp: str, name: str) -> str:
    return next(d.strip() for d in csp.split(";") if d.strip().startswith(name))


def test_build_csp_appends_extra_to_connect_src_only():
    csp = appmod._build_csp("http://localhost:* http://127.0.0.1:*")
    # connect-src carries 'self' PLUS the exact configured origins, in order.
    assert _directive(csp, "connect-src") == "connect-src 'self' http://localhost:* http://127.0.0.1:*"
    # Every OTHER directive is byte-identical to the default — the widening touched connect-src ONLY.
    for name in ("default-src", "script-src", "style-src", "img-src", "font-src",
                 "frame-ancestors", "base-uri", "object-src"):
        assert _directive(csp, name) == _directive(EXPECTED_DEFAULT_CSP, name), name


def test_build_csp_accepts_comma_separated_too():
    csp = appmod._build_csp("http://localhost:*, http://127.0.0.1:*")
    assert _directive(csp, "connect-src") == "connect-src 'self' http://localhost:* http://127.0.0.1:*"


def test_build_csp_does_not_add_an_unconfigured_origin():
    # Only what config named appears — a bogus/unlisted origin is never present.
    csp = appmod._build_csp("http://localhost:*")
    assert "http://localhost:*" in csp
    assert "evil.example" not in csp
    assert "https://attacker" not in csp


def test_build_csp_widening_does_not_enable_eval_or_inline_script():
    # ADVERSARIAL: widening connect-src must NOT loosen the XSS-relevant directives.
    csp = appmod._build_csp("http://localhost:* http://127.0.0.1:*")
    assert _directive(csp, "script-src") == "script-src 'self'"
    assert "'unsafe-eval'" not in csp
    assert _directive(csp, "default-src") == "default-src 'self'"
    assert _directive(csp, "object-src") == "object-src 'none'"


def test_build_csp_ignores_blank_and_empty_tokens():
    # A value peppered with blanks/empty commas yields exactly the real origins — never a stray token.
    csp = appmod._build_csp("  , http://localhost:* ,, ")
    assert _directive(csp, "connect-src") == "connect-src 'self' http://localhost:*"


# --- behavioral half: the seam wired through create_app's security-headers middleware ----------------


def _oidc_settings(**overrides) -> Settings:
    """A minimal VALID oidc config so create_app()'s fail-closed validate_auth_config boots (mirrors
    test_cors_allowlist_seam / test_security_headers). Overrides layer on top."""
    base = dict(
        auth_mode="oidc",
        auth_session_secret="x" * 40,
        auth_oidc_issuer="https://cognito-idp.us-west-2.amazonaws.com/us-west-2_mJcA5sHgc",
        auth_oidc_client_id="testclient",
        auth_oidc_redirect_url="https://example.cloudfront.net/api/auth/callback",
    )
    base.update(overrides)
    return Settings(**base)


def test_oidc_app_unset_emits_byte_identical_csp():
    c = TestClient(appmod.create_app(settings=_oidc_settings()))
    r = c.get("/api/health")
    assert r.headers.get("content-security-policy") == EXPECTED_DEFAULT_CSP


def test_oidc_app_set_emits_widened_connect_src():
    c = TestClient(appmod.create_app(
        settings=_oidc_settings(csp_connect_src_extra="http://localhost:* http://127.0.0.1:*")))
    r = c.get("/api/health")
    csp = r.headers.get("content-security-policy")
    assert csp is not None
    assert _directive(csp, "connect-src") == "connect-src 'self' http://localhost:* http://127.0.0.1:*"
    # script-src is still locked tight on the live response too.
    assert _directive(csp, "script-src") == "script-src 'self'"
    assert "'unsafe-eval'" not in csp
