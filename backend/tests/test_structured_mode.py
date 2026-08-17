"""structured_output_mode() — the per-model capability gate for request-shaping.

The load-bearing red-team finding (fix 1): a PURE `supports_response_schema` gate fails toward the
BROKEN path for OpenAI. litellm's static model_cost map returns False for future ids litellm hasn't
catalogued (gpt-5.7/gpt-6) → the naive gate routes them to forced-tools → the exact
tools-on-chat-completions 400 this gate exists to kill. So the gate is PROVIDER-AWARE: any OpenAI
model (catalogued or not) defaults to json_schema; non-OpenAI consults litellm metadata.
"""
from unittest import mock

from stoa.providers.capabilities import structured_output_mode


def test_openai_catalogued_model_is_json_schema():
    assert structured_output_mode("openai/gpt-5.5") == "json_schema"


def test_openai_UNKNOWN_future_model_is_json_schema_not_function():
    """The single biggest red-team finding: an uncatalogued FUTURE OpenAI reasoning model must NOT
    route to forced-tools (which 400s). Even if litellm reports supports_response_schema=False for it,
    the provider-aware default keeps OpenAI on json_schema."""
    with mock.patch("stoa.providers.capabilities._supports_response_schema", return_value=False):
        assert structured_output_mode("openai/gpt-6") == "json_schema"
        assert structured_output_mode("openai/gpt-5.7-helios") == "json_schema"
        assert structured_output_mode("openai/o5-pro") == "json_schema"


def test_bare_id_is_treated_as_openai_and_json_schema():
    # A bare id (no provider prefix) is litellm's OpenAI default → json_schema.
    with mock.patch("stoa.providers.capabilities._supports_response_schema", return_value=False):
        assert structured_output_mode("gpt-5.6-sol") == "json_schema"


def test_anthropic_direct_is_json_schema():
    with mock.patch("stoa.providers.capabilities._supports_response_schema", return_value=True):
        assert structured_output_mode("anthropic/claude-opus-4-8") == "json_schema"


def test_bedrock_claude_resolves_to_function_despite_metadata():
    """BUG-1 (the DEFAULT Bedrock deploy can't ingest): litellm's static metadata reports
    supports_response_schema=True for Bedrock Claude, but the json_schema shape litellm actually emits
    — Bedrock Converse's `output_config` — is REJECTED at runtime ('output_config.format: Extra inputs
    are not permitted'). So the per-model gate must route Bedrock Claude (opus/sonnet/haiku, incl. the
    dated inference-profile ids) straight to 'function' — never emit the shape it knows Bedrock rejects
    — so a stock Bedrock deploy ingests out-of-the-box with no wasted 400+retry per EXTRACT/DESCRIBE.
    Anthropic-DIRECT (which genuinely honors json_schema) is unaffected."""
    with mock.patch("stoa.providers.capabilities._supports_response_schema", return_value=True):
        assert structured_output_mode("bedrock/us.anthropic.claude-opus-4-8") == "function"
        assert structured_output_mode(
            "bedrock/us.anthropic.claude-haiku-4-5-20251001-v1:0") == "function"
        assert structured_output_mode("bedrock/us.anthropic.claude-sonnet-4-5") == "function"
        assert structured_output_mode("bedrock/anthropic.claude-3-5-sonnet-20240620-v1:0") == "function"
        # Anthropic-direct still honors metadata → json_schema (only the Bedrock transport is broken).
        assert structured_output_mode("anthropic/claude-opus-4-8") == "json_schema"


def test_bedrock_claude_override_still_wins_over_the_function_gate():
    """(iii) The model_structured_mode override must still win over the Bedrock→function gate:
    forcing json_schema on Bedrock Claude returns 'json_schema' (the C-cell A/B lever + operator escape
    hatch) — the runtime auto-fallback then catches the Bedrock rejection. Forcing function returns
    function."""
    assert structured_output_mode(
        "bedrock/us.anthropic.claude-opus-4-8", override="json_schema") == "json_schema"
    assert structured_output_mode(
        "bedrock/us.anthropic.claude-opus-4-8", override="function") == "function"


def test_ollama_falls_back_to_function():
    # Ollama/weak-local reports no response-schema support → stays on the proven forced-tool path
    # (further protected by repair-retry + text fallback).
    with mock.patch("stoa.providers.capabilities._supports_response_schema", return_value=False):
        assert structured_output_mode("ollama_chat/qwen3:32b") == "function"


def test_unknown_non_openai_provider_falls_back_to_function():
    with mock.patch("stoa.providers.capabilities._supports_response_schema", return_value=False):
        assert structured_output_mode("cohere/command-r") == "function"


def test_metadata_exception_is_safe_defaulted_to_function_for_non_openai():
    # If litellm's metadata lookup throws, a non-OpenAI model safe-defaults to today's behavior.
    with mock.patch("stoa.providers.capabilities._supports_response_schema",
                    side_effect=RuntimeError("boom")):
        assert structured_output_mode("bedrock/us.anthropic.claude-opus-4-8") == "function"
        # …but OpenAI still json_schema (never consults the flaky gate).
        assert structured_output_mode("openai/gpt-6") == "json_schema"


# --- eval A/B lever + operator escape hatch (red-team fix 4): force a mode on the same model -------

def test_structured_mode_override_forces_mode_regardless_of_model():
    """An explicit override wins over the per-model gate — the lever that lets a RUN_EVAL A/B compare
    forced-tool vs json_schema on the SAME model (hold everything else fixed), and an operator escape
    hatch if litellm's metadata is ever wrong for an id."""
    assert structured_output_mode("openai/gpt-5.5", override="function") == "function"
    assert structured_output_mode("ollama_chat/qwen3:32b", override="json_schema") == "json_schema"


def test_structured_mode_override_none_uses_the_gate():
    assert structured_output_mode("openai/gpt-5.5", override=None) == "json_schema"


def test_resolve_model_config_carries_structured_mode_override():
    from stoa.config import Settings
    from stoa.providers.models import resolve_model_config
    cfg = resolve_model_config(
        Settings(_env_file=None, llm_provider="bedrock", model_structured_mode="function"))
    assert cfg.structured_mode_override == "function"


def test_resolve_model_config_structured_mode_override_defaults_none():
    from stoa.config import Settings
    from stoa.providers.models import resolve_model_config
    cfg = resolve_model_config(Settings(_env_file=None, llm_provider="bedrock"))
    assert cfg.structured_mode_override is None
