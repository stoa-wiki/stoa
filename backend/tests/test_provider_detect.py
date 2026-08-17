"""Provider auto-detect for zero-config stdio. Precedence bedrock → openai → anthropic → google →
ollama; loud `fake` fallback only when nothing is configured; an explicit STOA_LLM_PROVIDER is
always respected (tests + intentional fake). Deterministic + explainable."""
from __future__ import annotations

from stoa.providers.detect import detect_llm_provider


def _env(**kw) -> dict[str, str]:
    return {k: v for k, v in kw.items() if v is not None}


def test_explicit_provider_is_respected():
    # STOA_LLM_PROVIDER present in the env → the user chose it; never auto-detect over it.
    got, reason = detect_llm_provider(_env(STOA_LLM_PROVIDER="fake"))
    assert got == "fake"
    assert "STOA_LLM_PROVIDER" in reason and "explicit" in reason.lower()
    got, _ = detect_llm_provider(_env(STOA_LLM_PROVIDER="openai", OPENAI_API_KEY="present"))
    assert got == "openai"


def test_empty_provider_is_treated_as_unset():
    # "" is not a real choice — fall through to auto-detect (see the `if explicit:` comment).
    got, _ = detect_llm_provider(_env(STOA_LLM_PROVIDER="", OPENAI_API_KEY="present"))
    assert got == "openai"
    got, _ = detect_llm_provider(_env(STOA_LLM_PROVIDER=""))
    assert got == "fake"


def test_detects_bedrock_from_aws_creds():
    got, reason = detect_llm_provider(_env(AWS_PROFILE="default"))
    assert got == "bedrock"
    assert "AWS" in reason


def test_detects_bedrock_from_access_key():
    got, _ = detect_llm_provider(_env(AWS_ACCESS_KEY_ID="AKIA..."))
    assert got == "bedrock"


def test_openai_key_detects_openai():
    got, _ = detect_llm_provider(_env(OPENAI_API_KEY="present"))
    assert got == "openai"


def test_anthropic_key_detects_anthropic():
    got, _ = detect_llm_provider(_env(ANTHROPIC_API_KEY="present"))
    assert got == "anthropic"


def test_google_key_detects_google():
    # GAP 2: litellm's ambient GEMINI_API_KEY is enough to auto-select google (mirrors OPENAI_API_KEY).
    got, _ = detect_llm_provider(_env(GEMINI_API_KEY="present"))
    assert got == "google"


def test_stoa_google_key_detects_google_only_cred():
    # Only the Google env cred present → provider is "google".
    got, _ = detect_llm_provider(_env(STOA_GOOGLE_API_KEY="g-present"))
    assert got == "google"


def test_ollama_url_detects_ollama():
    got, _ = detect_llm_provider(_env(STOA_OLLAMA_BASE_URL="http://localhost:11434"))
    assert got == "ollama"


def test_precedence_bedrock_wins_over_openai():
    # Multiple present → deterministic precedence (bedrock first), reason names the pick.
    got, reason = detect_llm_provider(_env(AWS_PROFILE="default", OPENAI_API_KEY="present"))
    assert got == "bedrock"
    assert "bedrock" in reason.lower() or "AWS" in reason


def test_nothing_configured_falls_back_to_fake_loudly():
    got, reason = detect_llm_provider(_env())
    assert got == "fake"
    # The reason must be a loud, actionable warning (the caller logs it to stderr).
    assert "fake" in reason.lower() and ("no" in reason.lower() or "not" in reason.lower())


# --- STOA_-prefixed alternate triggers: each `or` branch's second key detects its provider, and
# the reason names the key that actually fired (never misattributes a Bedrock bearer token to AWS
# creds, nor an alternate key to the non-prefixed var name). --------------------------------------

def test_stoa_bedrock_api_key_detects_bedrock_with_accurate_reason():
    got, reason = detect_llm_provider(_env(STOA_BEDROCK_API_KEY="bedrock-bearer-token"))
    assert got == "bedrock"
    # A Bedrock bearer token is NOT AWS creds — the reason must not claim it is.
    assert "API key" in reason and "STOA_BEDROCK_API_KEY" in reason
    assert "AWS credentials" not in reason


def test_stoa_openai_api_key_detects_openai_with_accurate_reason():
    got, reason = detect_llm_provider(_env(STOA_OPENAI_API_KEY="present"))
    assert got == "openai"
    assert "STOA_OPENAI_API_KEY" in reason


def test_stoa_anthropic_api_key_detects_anthropic_with_accurate_reason():
    got, reason = detect_llm_provider(_env(STOA_ANTHROPIC_API_KEY="present"))
    assert got == "anthropic"
    assert "STOA_ANTHROPIC_API_KEY" in reason


def test_gemini_api_key_detects_google_with_accurate_reason():
    got, reason = detect_llm_provider(_env(GEMINI_API_KEY="present"))
    assert got == "google"
    assert "GEMINI_API_KEY" in reason


def test_stoa_google_api_key_detects_google_with_accurate_reason():
    got, reason = detect_llm_provider(_env(STOA_GOOGLE_API_KEY="present"))
    assert got == "google"
    assert "STOA_GOOGLE_API_KEY" in reason


def test_precedence_google_beats_ollama_but_loses_to_anthropic():
    # Appended after anthropic, before ollama — others keep their relative order.
    got, _ = detect_llm_provider(_env(STOA_GOOGLE_API_KEY="g", STOA_OLLAMA_BASE_URL="http://x:11434"))
    assert got == "google"
    got, _ = detect_llm_provider(_env(ANTHROPIC_API_KEY="a", GEMINI_API_KEY="g"))
    assert got == "anthropic"


def test_ollama_host_detects_ollama_with_accurate_reason():
    got, reason = detect_llm_provider(_env(OLLAMA_HOST="http://localhost:11434"))
    assert got == "ollama"
    assert "OLLAMA_HOST" in reason
