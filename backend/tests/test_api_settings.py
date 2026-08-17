"""Settings API: GET returns redacted creds (presence only), PUT saves + strips masks, catalog is
offline, validate calls the provider (mocked). Uses client_db (real-DB TestClient)."""
from unittest import mock


def test_get_settings_returns_redacted(client_db):
    r = client_db.get("/settings")
    assert r.status_code == 200
    body = r.json()
    assert "openai_api_key_set" in body and "openai_api_key" not in body


def test_get_settings_shows_env_effective_defaults_on_fresh_instance(client_db):
    # A fresh instance (blank DB row) must surface its ENV-configured defaults, not a blank row —
    # so the Settings drawer isn't empty. Override the settings dep to simulate env config.
    from stoa.api import deps
    from stoa.config import Settings
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_settings_dep] = lambda: Settings(
        _env_file=None, llm_provider="bedrock", aws_region="us-west-2", openai_api_key="sk-env")
    body = client_db.get("/settings").json()
    assert body["llm_provider"] == "bedrock"        # from env, not the blank DB row
    assert body["aws_region"] == "us-west-2"
    assert body["openai_api_key_set"] is True        # env-supplied key counts as "set"
    assert "sk-env" not in str(body)                 # but never echoed


def test_get_settings_owner_sees_model_boundary(client_db):
    # OWNER (none-mode default → implicit owner) sees the approved inference boundary — the parsed
    # STOA_MODEL_ALLOWED_PREFIXES list — as a READ-ONLY field on the effective view.
    from stoa.api import deps
    from stoa.config import Settings
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_settings_dep] = lambda: Settings(
        _env_file=None, model_allowed_prefixes="bedrock/,local/")
    try:
        body = client_db.get("/settings").json()
        assert body["model_allowed_prefixes"] == ["bedrock/", "local/"]
    finally:
        app.dependency_overrides.pop(deps.get_settings_dep, None)


def test_get_settings_owner_empty_boundary_is_empty_list(client_db):
    # Feature OFF (no boundary configured): the owner still gets the key, as an EMPTY list — so the
    # frontend can render the calm "no boundary set" line rather than inferring absence.
    body = client_db.get("/settings").json()   # none-mode owner, no STOA_MODEL_ALLOWED_PREFIXES
    assert body["model_allowed_prefixes"] == []


def test_get_settings_non_owner_never_sees_boundary(client_db):
    # A NON-owner authenticated caller may read config (the read is open to any authed caller) but the
    # boundary key is OWNER-ONLY — it must be entirely ABSENT for them, never merely empty.
    from stoa.api import deps
    from stoa.auth.deps import current_identity
    from stoa.auth.identity import Identity
    from stoa.config import Settings
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_settings_dep] = lambda: Settings(
        _env_file=None, model_allowed_prefixes="bedrock/,local/")
    app.dependency_overrides[current_identity] = lambda: Identity(
        subject="oidc|member", email="member@x.io", is_owner=False, source="oidc")
    try:
        body = client_db.get("/settings").json()
        assert "model_allowed_prefixes" not in body       # owner-only — absent for a non-owner
        assert "openai_api_key_set" in body               # the everyday config read still works
    finally:
        app.dependency_overrides.pop(current_identity, None)
        app.dependency_overrides.pop(deps.get_settings_dep, None)


def test_put_settings_cannot_set_model_boundary(client_db):
    # The boundary is a SECURITY property that must stay env-only. Injecting it through the mutation
    # surface must be IGNORED (never persisted, never widened) — the env-derived boundary is unchanged.
    from stoa.api import deps
    from stoa.config import Settings
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_settings_dep] = lambda: Settings(
        _env_file=None, model_allowed_prefixes="bedrock/")
    try:
        r = client_db.put("/settings", json={"llm_provider": "openai",
                                             "model_allowed_prefixes": ["openai/", "evil/"]})
        assert r.status_code == 200
        # The PUT response must never echo the injected value (the field is not part of the mutation
        # surface at all — absent, or at most the env-derived boundary)...
        assert r.json().get("model_allowed_prefixes") != ["openai/", "evil/"]
        # ...and a fresh read still reflects the env-derived boundary, proving nothing was persisted.
        body = client_db.get("/settings").json()
        assert body["model_allowed_prefixes"] == ["bedrock/"]
    finally:
        app.dependency_overrides.pop(deps.get_settings_dep, None)


def test_put_settings_saves_and_redacts(client_db):
    r = client_db.put("/settings", json={"llm_provider": "openai", "openai_api_key": "sk-secret",
                                         "model_chat": "openai/gpt-5.5"})
    assert r.status_code == 200
    body = r.json()
    assert body["llm_provider"] == "openai"
    assert body["openai_api_key_set"] is True
    assert "sk-secret" not in str(body)
    r2 = client_db.put("/settings", json={"openai_api_key": "********"})
    assert r2.json()["openai_api_key_set"] is True  # masked placeholder didn't wipe the key


def test_put_settings_saves_and_redacts_google(client_db):
    # GAP 1 over the wire: the frontend sends google_api_key in the settings-update body — it must be
    # accepted (SettingsUpdate schema), persisted, and read back redacted, exactly like openai.
    r = client_db.put("/settings", json={"llm_provider": "google", "google_api_key": "g-secret",
                                         "model_chat": "gemini/gemini-pro-latest"})
    assert r.status_code == 200
    body = r.json()
    assert body["llm_provider"] == "google"
    assert body["google_api_key_set"] is True
    assert "g-secret" not in str(body)
    r2 = client_db.put("/settings", json={"google_api_key": "********"})
    assert r2.json()["google_api_key_set"] is True  # masked placeholder didn't wipe the key


def test_catalog_endpoint_is_offline(client_db):
    r = client_db.get("/models/catalog?provider=bedrock")
    assert r.status_code == 200
    assert any(m["id"] == "bedrock/us.anthropic.claude-opus-4-8" for m in r.json()["chat"])


def test_models_catalog_union_when_no_provider_arg(client_db):
    # A bedrock-configured instance (a region is set — as every real deploy sets STOA_AWS_REGION):
    # bedrock is in the union; ollama is NOT — its base URL defaults to "", so an
    # unconfigured instance never offers it. (there is no stoa region default, so bedrock is
    # only "configured" when a region/key is actually present — simulate that via the settings dep.)
    from stoa.api import deps
    from stoa.config import Settings
    app = client_db._stoa_app
    app.dependency_overrides[deps.get_settings_dep] = lambda: Settings(
        _env_file=None, llm_provider="bedrock", aws_region="us-west-2")
    r = client_db.get("/models/catalog")
    assert r.status_code == 200
    body = r.json()
    provs = {m["provider"] for m in body["chat"]}
    assert "bedrock" in provs
    assert "ollama" not in provs


def test_models_catalog_single_provider_still_works(client_db):
    r = client_db.get("/models/catalog?provider=openai")
    assert r.status_code == 200
    chat_ids = {m["id"] for m in r.json()["chat"]}
    assert "openai/gpt-5.5" in chat_ids


def test_validate_provider_endpoint(client_db):
    # complete() is now a direct (non-streaming) call → mock a single response object, not a stream.
    resp = mock.Mock(choices=[mock.Mock(message=mock.Mock(content="ok"))])
    with mock.patch("stoa.providers.llm.litellm.completion", return_value=resp):
        r = client_db.post("/settings/validate-provider",
                           json={"provider": "openai", "model": "openai/gpt-5.5", "mode": "chat",
                                 "openai_api_key": "sk-x"})
    assert r.status_code == 200 and r.json()["ok"] is True


def test_validate_provider_uses_stored_creds_when_body_omits_them(client_db):
    # The brain-scope Apply gate calls validate with NO creds — at runtime the LLM resolves creds
    # from effective settings (DB overlay). So validate must overlay the stored instance key for any
    # cred the body omits, or validating an API-provider stage whose key lives in Settings falsely
    # fails. Store a key via PUT /settings (redacts on read, stores the secret), then validate with
    # no creds and assert the stored key reached validate_provider.
    client_db.put("/settings", json={"openai_api_key": "test-openai-key"})
    captured: dict = {}

    def _fake_validate(*, provider, model, mode, creds, allowed_prefixes=()):
        captured.update(creds)
        return True, "ok", None

    with mock.patch("stoa.api.routes.settings.validate_provider", _fake_validate):
        r = client_db.post("/settings/validate-provider",
                           json={"provider": "openai", "model": "openai/gpt-5.5", "mode": "chat"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert captured.get("openai_api_key") == "test-openai-key"


def test_validate_provider_body_creds_win_over_stored(client_db):
    # A freshly-typed body cred must win over the stored one (the user is testing a new key).
    client_db.put("/settings", json={"openai_api_key": "test-stored-key"})
    captured: dict = {}

    def _fake_validate(*, provider, model, mode, creds, allowed_prefixes=()):
        captured.update(creds)
        return True, "ok", None

    with mock.patch("stoa.api.routes.settings.validate_provider", _fake_validate):
        r = client_db.post("/settings/validate-provider",
                           json={"provider": "openai", "model": "openai/gpt-5.5", "mode": "chat",
                                 "openai_api_key": "test-fresh-key"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert captured.get("openai_api_key") == "test-fresh-key"
