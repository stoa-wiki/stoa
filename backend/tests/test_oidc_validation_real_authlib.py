"""EVIDENCE that stoa's OIDC login callback exercises authlib's REAL id_token
validation — and that every abuse dimension the AppSec review cares about is genuinely REJECTED.

The prior audit established that stoa is a direct OIDC RP and that authlib (1.7.2, backed by joserfc)
validates the id_token inside `client.authorize_access_token(request)` → `parse_id_token`: RS256
signature vs the provider JWKS, `iss`, `aud` (via the client_id / `azp` requirement — and
DIRECT aud membership too), `exp`/`iat`/`nbf`, and the `nonce`. BUT the only pre-existing
RP-flow test (test_auth_login_return_to.py) *stubs authorize_access_token out entirely*, so NONE of
that validation was actually exercised in CI.

This module closes that gap. It drives the REAL `/api/auth/login` → `/api/auth/callback` round-trip
over the real app (SessionMiddleware + DB) and does NOT stub `authorize_access_token` /
`parse_id_token`. Instead it lets authlib do its genuine work by controlling only the *network* seams
offline:
  - `load_server_metadata` → a controlled discovery doc (issuer + advertised algs), returned as the
    SAME object across calls so it models authlib's cached `server_metadata` faithfully (the Task-8
    alg-pin mutates it in place, exactly as in production),
  - `fetch_jwk_set`        → a local public JWK set (the key we mint with, or NOT, for bad-sig),
  - `fetch_access_token`   → returns a locally-minted `id_token` as the token-endpoint response.
Everything downstream of that — signature verification, `iss`/`aud`/`exp`/`iat`/`nbf`/`nonce` claim
validation, and stoa's Task-8 alg-pin + direct-aud hardening — is the real code path, as in production.

The login step is real too: authlib GENERATES the `nonce` (because the scope contains `openid`) and
stashes it in the signed session; we capture it via a `save_authorize_data` spy and mint the id_token
to match (or deliberately mismatch it). That both proves the nonce is enforced end-to-end AND that the
login leg actually emits one (the nonce-robustness contract — see providers_registry `_OIDC_SCOPE`).

Proven REJECTED (→ /?auth_error=login_failed, no `__Host-stoa_session` cookie minted) — each isolates
ONE defect and would ACCEPT the login if that single check were removed:
  bad signature, wrong `iss`, wrong `aud`, expired `exp`, mismatched `nonce`, absent `nonce`,
  `alg=none` (both a normal RS256 discovery AND a hostile discovery advertising `none`),
  HS256 key-confusion, aud/azp confusion matrix, aud omitting our client_id (+ `azp` spoof),
  missing essential claims (`sub`/`exp`/`aud`), a future `iat`/`nbf` beyond the 120s leeway, and
  replay of a consumed `(state, code)`.
Proven ACCEPTED (positive controls): a fully-valid token, and a list-`aud` token whose `azp` names us.
"""
from __future__ import annotations

import base64
import json
import time
import warnings

import pytest
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import KeySet, OctKey, RSAKey
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from stoa.auth.session import COOKIE_NAME
from stoa.models import Base

# --- local IdP crypto (never leaves the test process) --------------------------------------------
ISSUER = "https://idp.enterprise.test/oidc"
CLIENT_ID = "testclient"
_KID = "sig-key-1"
# The provider's real signing key (its public half is what fetch_jwk_set serves) ...
SIGNING_KEY = RSAKey.generate_key(2048, parameters={"kid": _KID})
# ... and an ATTACKER key with the SAME kid but a different modulus: a token it signs must fail the
# signature check against the published JWKS (kid matches, so authlib doesn't force-refetch — it just
# rejects the bad signature).
WRONG_KEY = RSAKey.generate_key(2048, parameters={"kid": _KID})
JWKS = KeySet([SIGNING_KEY]).as_dict(private=False)

# The controlled discovery document. Deliberately minimal: issuer (drives the iss claim option),
# RS256 alg, and dummy endpoints. No `jwks` here — the fetch_jwk_set seam supplies keys, so the
# bad-signature path never falls back to a real network fetch.
METADATA = {
    "issuer": ISSUER,
    "authorization_endpoint": ISSUER + "/authorize",
    "token_endpoint": ISSUER + "/token",
    "jwks_uri": ISSUER + "/jwks",
    "id_token_signing_alg_values_supported": ["RS256"],
    "_loaded_at": time.time(),
}

# A sentinel so a test can OMIT a claim entirely (distinct from setting it to None/empty).
_OMIT = object()


def _claims(nonce, *, iss=ISSUER, aud=CLIENT_ID, exp_delta=3600, include_nonce=True,
            sub="ent-user-1", email="user@enterprise.test", azp=_OMIT, iat_delta=0,
            nbf_delta=_OMIT) -> dict:
    """Build the id_token claim set. Every dimension is a knob so one test can flip exactly one thing;
    pass `_OMIT` to leave a claim out entirely (for the missing-essential-claim tests)."""
    now = int(time.time())
    claims: dict = {"email": email, "name": "Ent User"}
    if iss is not _OMIT:
        claims["iss"] = iss
    if sub is not _OMIT:
        claims["sub"] = sub
    if aud is not _OMIT:
        claims["aud"] = aud
    if exp_delta is not _OMIT:
        claims["exp"] = now + exp_delta
    if iat_delta is not _OMIT:
        claims["iat"] = now + iat_delta
    if include_nonce:
        claims["nonce"] = nonce
    if azp is not _OMIT:
        claims["azp"] = azp
    if nbf_delta is not _OMIT:
        claims["nbf"] = now + nbf_delta
    return claims


def _mint(*, nonce, key: RSAKey = SIGNING_KEY, alg: str = "RS256", **claim_kwargs) -> str:
    """Mint a signed id_token (JWS compact). Defaults produce a fully-VALID token for the current
    login's nonce; each kwarg lets one test flip a single claim/knob to prove that dimension."""
    return jwt.encode({"alg": alg, "kid": _KID}, _claims(nonce, **claim_kwargs), key)


def _b64url(obj: dict) -> str:
    return base64.urlsafe_b64encode(
        json.dumps(obj, separators=(",", ":")).encode()).rstrip(b"=").decode()


def _mint_alg_none(*, nonce, **claim_kwargs) -> str:
    """Craft an `alg=none` (UNSIGNED) token by hand — joserfc refuses to ENCODE `none`, so we assemble
    header.payload. with an empty signature segment, exactly as the classic 'none' downgrade attack."""
    return _b64url({"alg": "none", "typ": "JWT"}) + "." + _b64url(_claims(nonce, **claim_kwargs)) + "."


def _mint_hs256_confusion(*, nonce, **claim_kwargs) -> str:
    """HS256 key-confusion: sign with HS256 using the RSA PUBLIC key bytes as the HMAC secret — a token
    an attacker can forge knowing ONLY the (public) JWKS. joserfc binds HS* to symmetric keys, so with
    an RSA-only keyset it raises InvalidKeyTypeError; with our alg-pin the alg is stripped first. Either
    way the callback rejects it."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # OctKey warns when handed asymmetric-looking bytes — intended here
        secret = OctKey.import_key(SIGNING_KEY.as_pem(private=False))
    return jwt.encode({"alg": "HS256", "kid": _KID}, _claims(nonce, **claim_kwargs), secret)


def _session_cookie_set(resp) -> bool:
    """True iff the response mints the stoa session cookie (__Host-stoa_session) — the ground-truth
    that a login SUCCEEDED. Reads every Set-Cookie header (there are several: the SessionMiddleware
    cookie rides along too, so match by name)."""
    set_cookie = " ".join(v for k, v in resp.headers.multi_items() if k.lower() == "set-cookie")
    return COOKIE_NAME in set_cookie


@pytest.fixture()
def oidc_validation_client(pg_url, monkeypatch):
    """A TestClient on a REAL oidc-mode app (legacy `stoa_idp` single-provider path — the deployed
    Cognito shape), DB-backed. Only the network seams are controlled; authlib's id_token validation
    runs for real. Yields `(run_flow, captured)` where `run_flow(token_factory, metadata=None)` drives
    login→callback (optionally overriding the discovery doc), `run_flow.replay()` re-fires the callback
    with the SAME (state, code), and `captured` exposes the login-generated nonce/state."""
    from authlib.integrations.starlette_client import StarletteOAuth2App

    from stoa.api import deps

    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_issuer", ISSUER, raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_client_id", CLIENT_ID, raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_client_secret", "secret", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_providers", "", raising=False)
    monkeypatch.setattr(deps._settings, "auth_session_secret", "x" * 40, raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_redirect_url",
                        "https://example.cloudfront.net/api/auth/callback", raising=False)

    engine = create_engine(pg_url, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)

    def _session_override():
        s = factory()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    from stoa.api.app import create_app
    app = create_app()
    app.dependency_overrides[deps.get_session] = _session_override
    # base_url=https so the Secure SessionMiddleware cookie set on /login rides to /callback (the
    # stashed nonce/state live there). follow_redirects=False so we can read the callback's Location.
    client = TestClient(app, base_url="https://testserver")
    client.follow_redirects = False

    captured: dict = {}
    holder: dict = {}
    # Per-flow discovery doc. `_fake_metadata` returns THIS SAME object every call (not a copy) so it
    # models authlib's cached `self.server_metadata` — the Task-8 alg-pin mutates it in place, and the
    # subsequent parse_id_token reads the mutation, exactly as in production.
    meta_state: dict = {"metadata": dict(METADATA)}

    # --- control ONLY the network seams; parse_id_token stays real ---------------------------------
    async def _fake_metadata(self):
        return meta_state["metadata"]

    async def _fake_jwks(self, force=False):
        return dict(JWKS)

    async def _fake_token(self, *args, **kwargs):
        # The token-endpoint response: our locally-minted id_token. authlib then validates it for real.
        return {"id_token": holder["id_token"], "access_token": "server-access-token",
                "token_type": "Bearer"}

    real_save = StarletteOAuth2App.save_authorize_data

    async def _capture_save(self, request, **kwargs):
        # authorize_redirect calls this with the authlib-generated nonce + state; capture then delegate
        # so the real state_data (incl. nonce) is stashed in the session for the callback to validate.
        captured["nonce"] = kwargs.get("nonce")
        captured["state"] = kwargs.get("state")
        return await real_save(self, request, **kwargs)

    monkeypatch.setattr(StarletteOAuth2App, "load_server_metadata", _fake_metadata, raising=True)
    monkeypatch.setattr(StarletteOAuth2App, "fetch_jwk_set", _fake_jwks, raising=True)
    monkeypatch.setattr(StarletteOAuth2App, "fetch_access_token", _fake_token, raising=True)
    monkeypatch.setattr(StarletteOAuth2App, "save_authorize_data", _capture_save, raising=True)

    def _callback():
        return client.get("/api/auth/callback",
                          params={"state": captured["state"], "code": "auth-code"})

    def run_flow(token_factory, metadata=None):
        """Drive a real login (authlib mints+stashes a nonce) then the callback with a minted token.
        `token_factory(nonce)` returns the id_token string to feed the (stubbed) token endpoint.
        `metadata` (optional) overrides the discovery doc for this flow (fresh, unmutated per call)."""
        captured.clear()
        meta_state["metadata"] = dict(metadata if metadata is not None else METADATA)
        r1 = client.get("/api/auth/login")
        assert r1.status_code in (302, 307), r1.status_code
        nonce = captured.get("nonce")
        # Nonce-robustness proof: the login leg ACTUALLY emitted a nonce (scope contains `openid`).
        assert nonce, "login must generate an OIDC nonce (scope has 'openid')"
        holder["id_token"] = token_factory(nonce)
        return _callback()

    # Re-fire the callback with the SAME (state, code) the login produced — for the replay test. The
    # state persists in `captured` (run_flow does not clear it afterwards).
    run_flow.replay = _callback

    yield run_flow, captured

    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    engine.dispose()


# --- positive control -----------------------------------------------------------------------------

def test_valid_id_token_accepted_and_session_minted(oidc_validation_client):
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce))
    assert r.status_code in (302, 303, 307)
    assert "auth_error" not in r.headers["location"]     # SUCCESS, not login_failed
    assert _session_cookie_set(r)                        # a stoa session WAS minted


# --- negative: each id_token-validation dimension is rejected by the REAL authlib path ------------

def test_bad_signature_rejected(oidc_validation_client):
    # Signed with WRONG_KEY (same kid, different key) → RS256 signature check fails vs the JWKS.
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, key=WRONG_KEY))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_wrong_issuer_rejected(oidc_validation_client):
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, iss="https://evil-idp.example/oidc"))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_wrong_audience_rejected(oidc_validation_client):
    # aud != our client_id, with no `azp`. authlib enforces the audience via the OIDC `azp`
    # requirement (when aud != client_id and no azp is present → MissingClaimError('azp')), so a token
    # minted for a DIFFERENT relying party is rejected — the audience-confusion attack is closed.
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, aud="a-different-relying-party"))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_expired_token_rejected(oidc_validation_client):
    # exp 1h in the past — well beyond authlib's 120s leeway.
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, exp_delta=-3600))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_mismatched_nonce_rejected(oidc_validation_client):
    # Token carries a nonce that does NOT match the one authlib stashed at login → replay/CSRF guard.
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce="not-" + nonce))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_absent_nonce_rejected(oidc_validation_client):
    # Token omits the nonce entirely while the login stashed one → still rejected (fail-closed).
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, include_nonce=False))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


# --- algorithm-downgrade / key-confusion evidence -----------------------------------------

def test_alg_none_rejected_normal_discovery(oidc_validation_client):
    """An `alg=none` (UNSIGNED) token is rejected when the IdP advertises the normal RS256 alg:
    authlib restricts joserfc to the advertised algs, so `none` is not permitted (baseline defense —
    a well-behaved deployment). Would ACCEPT if signature/alg validation were bypassed."""
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint_alg_none(nonce=nonce))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_alg_none_rejected_even_if_discovery_advertises_none(oidc_validation_client):
    """LOAD-BEARING for stoa's Task-8 alg-pin. A HOSTILE discovery doc advertises `alg=none`; without
    the pin, authlib would hand joserfc `algorithms=['none']` and the UNSIGNED token would be ACCEPTED
    (confirmed against joserfc 1.7.2). secure_id_token_options strips `none` from the advertised list
    IN PLACE, so the token is rejected. Removing the pin flips this to a minted session → genuine."""
    run_flow, _ = oidc_validation_client
    hostile = dict(METADATA, id_token_signing_alg_values_supported=["none"])
    r = run_flow(lambda nonce: _mint_alg_none(nonce=nonce), metadata=hostile)
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_hs256_key_confusion_rejected(oidc_validation_client):
    """HS256 key-confusion: token signed HS256 with the RSA PUBLIC-key bytes as the HMAC secret, and a
    hostile discovery doc advertising both RS256 AND HS256. Rejected end-to-end: stoa's alg-pin strips
    HS256 (and joserfc's key-type binding would otherwise reject HMAC-verifying with an RSA key —
    InvalidKeyTypeError; see test_joserfc_key_type_binding_rejects_hs256_with_rsa_key)."""
    run_flow, _ = oidc_validation_client
    hostile = dict(METADATA, id_token_signing_alg_values_supported=["RS256", "HS256"])
    r = run_flow(lambda nonce: _mint_hs256_confusion(nonce=nonce), metadata=hostile)
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_joserfc_key_type_binding_rejects_hs256_with_rsa_key():
    """Focused evidence for the SECOND layer red-team C cited: even if the alg-pin were absent and the
    IdP advertised HS256, joserfc REFUSES to HMAC-verify an HS256 token against an RSA key
    (InvalidKeyTypeError) — the structural close of the RS256↔HS256 confusion class."""
    from joserfc.errors import InvalidKeyTypeError
    now = int(time.time())
    claims = {"iss": ISSUER, "sub": "u", "aud": CLIENT_ID, "exp": now + 3600, "iat": now}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        secret = OctKey.import_key(SIGNING_KEY.as_pem(private=False))
    forged = jwt.encode({"alg": "HS256", "kid": _KID}, claims, secret)
    with pytest.raises(InvalidKeyTypeError):
        jwt.decode(forged, key=KeySet.import_key_set(JWKS), algorithms=["RS256", "HS256"])


# --- aud / azp confusion matrix + direct-aud pin ------------------------------------------

def test_aud_list_with_our_id_but_azp_attacker_rejected(oidc_validation_client):
    """aud = [our client_id, attacker] with azp = attacker → InvalidClaimError('azp') (azp, when
    present, MUST equal our client_id). A token whose authorized party is someone else is rejected."""
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, aud=[CLIENT_ID, "attacker-rp"], azp="attacker-rp"))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_aud_list_with_our_id_but_no_azp_rejected(oidc_validation_client):
    """aud = [our client_id, attacker] with NO azp → MissingClaimError('azp'): a multi-audience token
    MUST name the authorized party, and its absence is rejected (OIDC azp requirement)."""
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, aud=[CLIENT_ID, "attacker-rp"]))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_aud_omits_our_id_with_spoofed_azp_rejected(oidc_validation_client):
    """LOAD-BEARING for stoa's Task-8 direct-aud pin (residual reliance b). aud = [attacker] (our
    client_id is NOT a member) but azp = our client_id. authlib's azp check ALONE would ACCEPT this
    (single-audience aud != client_id, azp == client_id ⇒ ok). The explicit aud option requires our
    client_id to be IN aud → InvalidClaimError('aud'). Removing the aud option flips this to a minted
    session → genuine."""
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, aud=["attacker-rp"], azp=CLIENT_ID))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_aud_list_containing_our_id_with_matching_azp_accepted(oidc_validation_client):
    """POSITIVE control: aud = [our client_id, other] with azp = our client_id is spec-VALID (multi-
    audience token correctly naming us as the authorized party) → accepted. Proves the matrix/aud-pin
    rejects only genuinely-bad tokens, not every list-aud token."""
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, aud=[CLIENT_ID, "other-rp"], azp=CLIENT_ID))
    assert "auth_error" not in r.headers["location"]
    assert _session_cookie_set(r)


# --- missing essential claims (iss/sub/aud/exp/iat are ESSENTIAL for an id_token) ----------

def test_missing_sub_rejected(oidc_validation_client):
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, sub=_OMIT))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_missing_exp_rejected(oidc_validation_client):
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, exp_delta=_OMIT))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_missing_aud_rejected(oidc_validation_client):
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, aud=_OMIT))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


# --- future iat / nbf beyond the 120s leeway ----------------------------------------------

def test_future_iat_beyond_leeway_rejected(oidc_validation_client):
    """iat 1h in the FUTURE (beyond authlib's 120s leeway) → InvalidClaimError('iat', issued in the
    future). exp is kept comfortably valid so ONLY the iat dimension is under test."""
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, iat_delta=3600, exp_delta=7200))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


def test_future_nbf_beyond_leeway_rejected(oidc_validation_client):
    """A present-but-future `nbf` (not-before) beyond the 120s leeway → the token is not yet valid and
    is rejected. (nbf is optional; when present it MUST be honored.)"""
    run_flow, _ = oidc_validation_client
    r = run_flow(lambda nonce: _mint(nonce=nonce, nbf_delta=3600, exp_delta=7200))
    assert r.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(r)


# --- replay of a consumed (state, code) ---------------------------------------------------

def test_replay_of_consumed_state_and_code_rejected(oidc_validation_client):
    """Single-use state: the first callback SUCCEEDS (session minted) and consumes the state from the
    session; replaying the SAME (state, code) → get_state_data returns None → MismatchingStateError →
    login_failed, no session. Bounds the replay window regardless of the id_token's own validity."""
    run_flow, _ = oidc_validation_client
    first = run_flow(lambda nonce: _mint(nonce=nonce))
    assert "auth_error" not in first.headers["location"]
    assert _session_cookie_set(first)                    # first login succeeded

    replay = run_flow.replay()                           # same (state, code), no fresh login
    assert replay.headers["location"] == "/?auth_error=login_failed"
    assert not _session_cookie_set(replay)


# --- nonce robustness: the login leg emits a nonce, and the scope pins `openid` --------------------

def test_login_emits_nonce_and_scope_pins_openid(oidc_validation_client):
    """Explicit nonce-robustness guard. authlib auto-generates+verifies a nonce ONLY because the RP
    scope contains `openid`; a future scope edit that dropped it would silently disable nonce replay
    protection. Assert both halves of the contract: (1) the login round-trip actually produced a
    nonce, and (2) providers_registry pins `openid` into the scope (mirrored by an import-time assert
    there so removing it fails LOUDLY)."""
    run_flow, captured = oidc_validation_client
    run_flow(lambda nonce: _mint(nonce=nonce))
    assert captured["nonce"]                       # authorize_redirect emitted a nonce

    from stoa.auth.providers_registry import _OIDC_SCOPE
    assert "openid" in _OIDC_SCOPE.split()
