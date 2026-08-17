def test_auth_config_defaults_disabled(api_client):
    r = api_client.get("/auth/config")
    assert r.status_code == 200
    # none-mode: auth off AND group-sharing off (a groups claim is meaningless without oidc).
    assert r.json() == {"auth_enabled": False, "mode": "none", "group_sharing": False}


def test_auth_config_never_leaks_secrets(api_client, monkeypatch):
    # Even with oidc configured, the public endpoint returns booleans/mode + the group_sharing
    # capability flag ONLY — never a secret. No provider declares a groups claim here → False.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    r = api_client.get("/auth/config")
    body = r.json()
    assert set(body.keys()) == {"auth_enabled", "mode", "group_sharing"}
    assert body == {"auth_enabled": True, "mode": "oidc", "group_sharing": False}


def test_auth_config_group_sharing_true_when_provider_declares_groups_claim(api_client, monkeypatch):
    # group_sharing is TRUE iff at least one CONFIGURED provider declares a groups claim
    # (STOA_AUTH_OIDC_<SLUG>_GROUPS_CLAIM). The legacy single-provider path is slug `stoa_idp`.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_providers", "", raising=False)
    monkeypatch.setenv("STOA_AUTH_OIDC_STOA_IDP_GROUPS_CLAIM", "groups")
    body = api_client.get("/auth/config").json()
    assert body["group_sharing"] is True
    assert body["auth_enabled"] is True and body["mode"] == "oidc"


def test_auth_config_group_sharing_false_in_none_mode_even_with_groups_claim(api_client, monkeypatch):
    # Edge guard: a groups-claim env is meaningless when auth is off (none/proxy). group_sharing MUST
    # be False regardless, so the SPA never renders a group control on a no-auth deployment.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    monkeypatch.setenv("STOA_AUTH_OIDC_STOA_IDP_GROUPS_CLAIM", "groups")
    body = api_client.get("/auth/config").json()
    assert body["group_sharing"] is False


def test_auth_config_group_sharing_any_configured_provider(api_client, monkeypatch):
    # Multi-provider: ANY one provider with a groups claim flips it on (here `okta` has one, `google`
    # does not). Verifies the any(...) is over the CONFIGURED slugs, reading each slug's own env key.
    from stoa.api import deps
    monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
    monkeypatch.setattr(deps._settings, "auth_oidc_providers", "google,okta", raising=False)
    monkeypatch.setenv("STOA_AUTH_OIDC_OKTA_GROUPS_CLAIM", "roles")
    body = api_client.get("/auth/config").json()
    assert body["group_sharing"] is True
