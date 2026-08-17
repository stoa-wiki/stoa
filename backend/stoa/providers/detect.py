"""Zero-config LLM-provider auto-detection for the stdio MCP path.

The problem: Settings.llm_provider defaults to "fake" (the TEST provider). A real user who launches
`stoa mcp` without setting STOA_LLM_PROVIDER would silently get non-functional answers — a quiet
wrong-default, which the resiliency rule forbids. This resolves the provider from the environment
when the user did NOT explicitly choose one, and falls back to `fake` ONLY as a last resort with a
loud warning the caller prints to stderr.

Detection is on the RAW environment (not a built Settings), because "unset" and "explicitly fake"
are indistinguishable once Settings applies its "fake" default. If STOA_LLM_PROVIDER is present in
the env, the user chose it and we never override (the test suite + an intentional `fake` rely on
this). Precedence when unset: bedrock (AWS creds) → openai → anthropic → google → ollama → fake.
"""
from __future__ import annotations

from collections.abc import Mapping

# The AWS credential-chain signals that mean "bedrock is usable" without a stoa-specific var. We do
# NOT probe the network here (that would slow every launch); presence of any of these is the signal.
_AWS_CRED_KEYS = ("AWS_PROFILE", "AWS_ACCESS_KEY_ID", "AWS_ROLE_ARN",
                  "AWS_WEB_IDENTITY_TOKEN_FILE", "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI")


def detect_llm_provider(env: Mapping[str, str]) -> tuple[str, str]:
    """Return (provider, reason). `reason` is a human sentence for the launch log. Never raises.

    - Explicit STOA_LLM_PROVIDER in the env → respected verbatim.
    - Else detect by precedence bedrock → openai → anthropic → google → ollama.
    - Else "fake" with a LOUD reason (the caller warns on stderr).
    """
    # An empty string ("") is intentionally treated as UNSET: a blank STOA_LLM_PROVIDER is not a
    # real choice, so we fall through to auto-detection rather than honoring "" verbatim.
    explicit = env.get("STOA_LLM_PROVIDER")
    if explicit:
        return explicit, f"using STOA_LLM_PROVIDER={explicit} (set explicitly)."

    # Each reason names the signal that actually fired (AWS creds vs. a Bedrock bearer token vs. the
    # specific API-key var), so the launch log is never misleading about *why* a provider was picked.
    if any(env.get(k) for k in _AWS_CRED_KEYS):
        return "bedrock", "auto-detected 'bedrock' from AWS credentials in the environment."
    if env.get("STOA_BEDROCK_API_KEY"):
        return "bedrock", "auto-detected 'bedrock' from a Bedrock API key (STOA_BEDROCK_API_KEY)."
    if env.get("OPENAI_API_KEY"):
        return "openai", "auto-detected 'openai' from OPENAI_API_KEY."
    if env.get("STOA_OPENAI_API_KEY"):
        return "openai", "auto-detected 'openai' from STOA_OPENAI_API_KEY."
    if env.get("ANTHROPIC_API_KEY"):
        return "anthropic", "auto-detected 'anthropic' from ANTHROPIC_API_KEY."
    if env.get("STOA_ANTHROPIC_API_KEY"):
        return "anthropic", "auto-detected 'anthropic' from STOA_ANTHROPIC_API_KEY."
    if env.get("GEMINI_API_KEY"):
        return "google", "auto-detected 'google' from GEMINI_API_KEY."
    if env.get("STOA_GOOGLE_API_KEY"):
        return "google", "auto-detected 'google' from STOA_GOOGLE_API_KEY."
    if env.get("STOA_OLLAMA_BASE_URL"):
        return "ollama", "auto-detected 'ollama' from a configured Ollama base URL (STOA_OLLAMA_BASE_URL)."
    if env.get("OLLAMA_HOST"):
        return "ollama", "auto-detected 'ollama' from OLLAMA_HOST."

    return "fake", ("no LLM provider configured — falling back to the 'fake' test provider, which "
                    "returns non-functional placeholder answers. Set STOA_LLM_PROVIDER (bedrock/"
                    "openai/anthropic/google/ollama) + its credentials for real answers.")
