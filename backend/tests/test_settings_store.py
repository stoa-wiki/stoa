"""The settings store: a single row, env-seeds-then-DB-overrides effective config, and redaction
(secrets never serialized back). DB-backed — skips without Postgres."""
from stoa.config import Settings
from stoa.models import InstanceSettings
from stoa.settings_store import (
    configured_providers, effective_settings, get_settings_row, redacted_view, upsert_settings,
)


class _NoDbSession:
    """settings_store reads the single InstanceSettings row via session.get; for these pure-config
    tests we want env-only, so return a blank row (no DB-set fields) → effective == env, with
    no INSERT path taken."""
    def get(self, *_args, **_kwargs):
        return InstanceSettings(id=1)
    def begin_nested(self):
        raise AssertionError("not used in this test")


def test_configured_providers_bedrock_when_region_set_excludes_ollama():
    # The stoa region default (was "us-east-1") was dropped, so bedrock is "configured" only when a
    # region (or bedrock_api_key) is actually present — every real deploy sets STOA_AWS_REGION.
    # ollama_base_url defaults to "" so ollama is NOT reported configured until an operator sets a URL.
    env = Settings(_env_file=None, aws_region="us-west-2")
    provs = configured_providers(env, _NoDbSession())
    assert "bedrock" in provs
    assert "ollama" not in provs       # <-- the bug fix: no phantom Ollama
    assert "openai" not in provs
    assert "anthropic" not in provs


def test_configured_providers_bare_instance_reports_nothing():
    # A truly bare instance (no region, no keys, no ollama URL) reports NO configured provider —
    # this removed the phantom "bedrock is configured" that the old us-east-1 region default caused.
    env = Settings(_env_file=None)
    provs = configured_providers(env, _NoDbSession())
    assert provs == []


def test_configured_providers_includes_ollama_when_url_set():
    env = Settings(_env_file=None, ollama_base_url="http://gpu-box:11434")
    provs = configured_providers(env, _NoDbSession())
    assert "ollama" in provs


def test_configured_providers_includes_openai_when_key_set():
    env = Settings(_env_file=None, openai_api_key="test-openai-key")
    provs = configured_providers(env, _NoDbSession())
    assert "openai" in provs


def test_get_row_creates_default_when_absent(db_session):
    row = get_settings_row(db_session)
    assert row.id == 1
    assert row.llm_provider == ""  # unset → falls back to env


def test_upsert_then_effective_overlays_env(db_session):
    upsert_settings(db_session, {"llm_provider": "openai", "openai_api_key": "sk-live",
                                 "model_chat": "openai/gpt-5.5"})
    db_session.flush()
    env = Settings(_env_file=None, llm_provider="fake")  # env says fake
    eff = effective_settings(env, db_session)
    assert eff.llm_provider == "openai"             # DB wins
    assert eff.openai_api_key == "sk-live"
    assert eff.model_chat == "openai/gpt-5.5"


def test_effective_keeps_env_when_db_unset(db_session):
    get_settings_row(db_session)  # creates blank row
    db_session.flush()
    env = Settings(_env_file=None, llm_provider="bedrock", aws_region="us-west-2")
    eff = effective_settings(env, db_session)
    assert eff.llm_provider == "bedrock"
    assert eff.aws_region == "us-west-2"


def test_redacted_view_hides_secrets_reports_presence(db_session):
    upsert_settings(db_session, {"openai_api_key": "sk-secret", "anthropic_api_key": ""})
    db_session.flush()
    view = redacted_view(get_settings_row(db_session))
    assert view["openai_api_key_set"] is True
    assert view["anthropic_api_key_set"] is False
    import json
    assert "sk-secret" not in json.dumps(view)


def test_upsert_google_key_persists_and_round_trips_into_effective(db_session):
    # GAP 1: a Google key typed in the Settings drawer must persist to the instance_settings row and
    # overlay onto the effective runtime Settings exactly like openai/anthropic (DB wins over env).
    upsert_settings(db_session, {"llm_provider": "google", "google_api_key": "g-live",
                                 "model_chat": "gemini/gemini-pro-latest"})
    db_session.flush()
    assert get_settings_row(db_session).google_api_key == "g-live"   # written to the new column
    env = Settings(_env_file=None, llm_provider="fake")  # env says fake, no google key
    eff = effective_settings(env, db_session)
    assert eff.llm_provider == "google"              # DB wins
    assert eff.google_api_key == "g-live"            # DB key overlays onto effective Settings
    assert eff.model_chat == "gemini/gemini-pro-latest"


def test_redacted_view_reports_google_presence_without_leaking(db_session):
    upsert_settings(db_session, {"google_api_key": "g-super-secret"})
    db_session.flush()
    view = redacted_view(get_settings_row(db_session))
    assert view["google_api_key_set"] is True
    import json
    assert "g-super-secret" not in json.dumps(view)


def test_upsert_google_strips_masked_placeholder(db_session):
    # The redaction round-trip (UI sends back the mask for an untouched key) must not wipe the stored
    # Google secret — same no-op guard as the other cred fields.
    upsert_settings(db_session, {"google_api_key": "g-real"})
    db_session.flush()
    upsert_settings(db_session, {"google_api_key": "********"})  # masked placeholder
    db_session.flush()
    assert get_settings_row(db_session).google_api_key == "g-real"  # unchanged


def test_upsert_strips_masked_placeholder(db_session):
    upsert_settings(db_session, {"openai_api_key": "sk-real"})
    db_session.flush()
    upsert_settings(db_session, {"openai_api_key": "********"})  # masked placeholder
    db_session.flush()
    assert get_settings_row(db_session).openai_api_key == "sk-real"  # unchanged


def test_effective_view_overlays_env_and_redacts(db_session):
    # DB provider/model win over env; env-supplied creds still count as "set"; no secret echoed.
    upsert_settings(db_session, {"llm_provider": "openai", "model_chat": "openai/gpt-5.5"})
    db_session.flush()
    from stoa.settings_store import effective_view
    env = Settings(_env_file=None, llm_provider="bedrock", aws_region="us-west-2",
                   anthropic_api_key="fake-anthropic-cred-xyz")
    view = effective_view(env, db_session)
    assert view["llm_provider"] == "openai"
    assert view["aws_region"] == "us-west-2"
    assert view["model_chat"] == "openai/gpt-5.5"
    assert view["anthropic_api_key_set"] is True
    import json
    assert "fake-anthropic-cred-xyz" not in json.dumps(view)
