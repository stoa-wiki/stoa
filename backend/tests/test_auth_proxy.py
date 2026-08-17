import pytest
from stoa.config import Settings
from stoa.auth.proxy import ProxyGuardMisconfigured, validate_proxy_config, peer_trusted, read_proxy_identity


def _settings(**kw):
    return Settings(_env_file=None, **kw)


def test_boot_refused_when_proxy_mode_has_no_guard():
    s = _settings(auth_mode="proxy", auth_proxy_header="X-Auth-Request-Email")
    with pytest.raises(ProxyGuardMisconfigured):
        validate_proxy_config(s)


def test_boot_refused_when_no_header_named():
    s = _settings(auth_mode="proxy", auth_trusted_proxy_ips="127.0.0.1")
    with pytest.raises(ProxyGuardMisconfigured):
        validate_proxy_config(s)  # header is required


def test_underscore_header_rejected():
    s = _settings(auth_mode="proxy", auth_proxy_header="X_Auth_Request_Email",
                  auth_trusted_proxy_ips="127.0.0.1")
    with pytest.raises(ProxyGuardMisconfigured):
        validate_proxy_config(s)  # underscore-smuggling class (CVE-2025-64484)


def test_ip_allowlist_gates_trust():
    s = _settings(auth_mode="proxy", auth_proxy_header="X-Auth-Request-Email",
                  auth_trusted_proxy_ips="10.0.0.0/8")
    validate_proxy_config(s)  # ok
    assert peer_trusted(s, "10.1.2.3") is True
    assert peer_trusted(s, "192.168.1.1") is False


def test_wildcard_peer_refused_without_explicit_override():
    s = _settings(auth_mode="proxy", auth_proxy_header="X-Auth-Request-Email",
                  auth_trusted_proxy_ips="*")
    with pytest.raises(ProxyGuardMisconfigured):
        validate_proxy_config(s)


def test_identity_ignored_when_peer_untrusted():
    s = _settings(auth_mode="proxy", auth_proxy_header="X-Auth-Request-Email",
                  auth_trusted_proxy_ips="10.0.0.0/8")
    headers = {"x-auth-request-email": "attacker@evil.io"}
    # untrusted peer → identity is None (spoof-proof)
    assert read_proxy_identity(s, headers, peer_ip="192.168.1.1") is None
    ident = read_proxy_identity(s, headers, peer_ip="10.0.0.5")
    assert ident is not None and ident.email == "attacker@evil.io" and ident.source == "proxy"


def test_secret_only_config_rejects_spoofed_header_without_secret():
    s = _settings(auth_mode="proxy", auth_proxy_header="X-Auth-Request-Email",
                  auth_shared_secret="s3cret", auth_shared_secret_header="X-Stoa-Proxy-Secret")
    validate_proxy_config(s)  # boots
    headers = {"x-auth-request-email": "attacker@evil.io"}      # no secret header
    assert read_proxy_identity(s, headers, peer_ip="1.2.3.4") is None
    headers_bad = {**headers, "x-stoa-proxy-secret": "wrong"}
    assert read_proxy_identity(s, headers_bad, peer_ip="1.2.3.4") is None
    headers_ok = {**headers, "x-stoa-proxy-secret": "s3cret"}
    got = read_proxy_identity(s, headers_ok, peer_ip="1.2.3.4")
    assert got is not None and got.email == "attacker@evil.io"  # now provenance is proven


def test_ip_and_secret_are_anded():
    s = _settings(auth_mode="proxy", auth_proxy_header="X-Auth-Request-Email",
                  auth_trusted_proxy_ips="10.0.0.0/8",
                  auth_shared_secret="s3cret", auth_shared_secret_header="X-Stoa-Proxy-Secret")
    headers = {"x-auth-request-email": "u@x.io", "x-stoa-proxy-secret": "s3cret"}
    assert read_proxy_identity(s, headers, peer_ip="192.168.1.1") is None   # right secret, wrong peer
    assert read_proxy_identity(s, headers, peer_ip="10.0.0.5") is not None  # both pass


def test_jwt_only_config_rejects_unverified_token(monkeypatch):
    s = _settings(auth_mode="proxy", auth_jwt_jwks_url="https://idp.example/certs",
                  auth_jwt_header="Cf-Access-Jwt-Assertion")
    validate_proxy_config(s)  # boots (JWT provides identity, header not required)
    # no token present → None
    assert read_proxy_identity(s, {"cf-access-jwt-assertion": ""}, peer_ip="1.2.3.4") is None
    # a garbage/unverifiable token → None (fail-closed), header is NOT trusted
    import stoa.auth.proxy as P
    monkeypatch.setattr(P, "_resolve_jwt_key", lambda s, t: (_ for _ in ()).throw(ValueError("no key")))
    headers = {"cf-access-jwt-assertion": "garbage.token.here"}
    assert read_proxy_identity(s, headers, peer_ip="1.2.3.4") is None


def test_jwt_valid_token_yields_identity_from_claims(monkeypatch):
    import jwt as pyjwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv = key.private_bytes(serialization.Encoding.PEM,
                             serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    pub = key.public_key()
    s = _settings(auth_mode="proxy", auth_jwt_jwks_url="https://idp.example/certs",
                  auth_jwt_header="Cf-Access-Jwt-Assertion",
                  auth_jwt_audience="my-aud", auth_jwt_issuer="https://idp.example")
    token = pyjwt.encode({"sub": "user-123", "email": "real@x.io",
                          "aud": "my-aud", "iss": "https://idp.example"}, priv, algorithm="RS256")
    import stoa.auth.proxy as P
    monkeypatch.setattr(P, "_resolve_jwt_key", lambda s, t: pub)
    ident = read_proxy_identity(s, {"cf-access-jwt-assertion": token}, peer_ip="9.9.9.9")
    assert ident is not None
    assert ident.subject == "oidc|user-123"   # keyed on stable sub, NOT email
    assert ident.email == "real@x.io" and ident.source == "proxy"
