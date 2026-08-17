"""Per-model request-shaping capability gate.

`complete_structured` (EXTRACT/DESCRIBE) historically forced a single function tool_choice. OpenAI's
gpt-5.6 reasoning family REJECTS function tools on `/v1/chat/completions` outright ("Function tools
with reasoning_effort are not supported … use /v1/responses"), so forced-tools breaks ingest on the
latest models while plain chat + strict `response_format` json_schema works. This helper decides,
per resolved model id, whether to use strict json_schema (the modern, cross-provider path) or the
legacy forced-tool path.

RED-TEAM FIX 1 (the single biggest finding): a PURE `litellm.supports_response_schema` gate fails
toward the BROKEN path for OpenAI. That flag is keyed on litellm's bundled static `model_cost` map,
which returns False for any OpenAI id litellm hasn't shipped yet (gpt-5.7/gpt-6/o5-pro) → the naive
gate would route them to `function` → the exact tools-on-chat-completions 400 this gate exists to
kill. So the gate is PROVIDER-AWARE:
  * OpenAI (incl. a bare id, litellm's OpenAI default) → ALWAYS `json_schema`. Plain chat + strict
    Structured Outputs work for every OpenAI chat model, catalogued or not; forced-tools 400s on the
    reasoning family. json_schema is the safe default and self-corrects for future ids.
  * Bedrock Claude (BUG-1, 2026-08-12) → ALWAYS `function`. litellm reports
    supports_response_schema=True for Bedrock Claude, but the json_schema shape it actually emits —
    Bedrock Converse's `output_config` field — is REJECTED by the Bedrock API at runtime
    ('output_config.format: Extra inputs are not permitted'), so a metadata-driven gate would route a
    stock Bedrock deploy to a shape that hard-fails every EXTRACT/DESCRIBE ingest. The forced-tool path
    works today, so we route Bedrock Claude straight to it (no wasted 400 + fallback per call).
  * every other provider → consult litellm metadata: `json_schema` when the model supports a response
    schema (Anthropic-direct / newer Ollama), else the proven `function` path (Ollama/weak
    local + unknown), which is further protected by the repair-retry loop + text fallback.
The runtime fallback in `complete_structured` (red-team fix 2) is the belt-and-suspenders that makes
even a wrong gate decision degrade instead of hard-failing — it now also recognizes the Bedrock
`output_config` rejection, so an override that forces json_schema on Bedrock still degrades gracefully.
"""
from __future__ import annotations


def _provider_of(model: str) -> str:
    """The litellm provider prefix; a bare id (no '/') is OpenAI, litellm's default."""
    if not model:
        return ""
    return model.split("/", 1)[0] if "/" in model else "openai"


def _supports_response_schema(model: str) -> bool:
    """Thin wrapper over litellm's static capability flag, isolated so tests can patch it and so an
    import/lookup error is contained. Never raises to the caller here — callers decide the default."""
    from litellm.utils import supports_response_schema
    return bool(supports_response_schema(model))


def _is_bedrock_claude(model: str) -> bool:
    """True for a Claude model served through Bedrock (`bedrock/` or the managed `bedrock_mantle/`
    prefix). BUG-1: litellm's static metadata reports supports_response_schema=True for these, but the
    json_schema shape it actually emits — Bedrock Converse's `output_config` field — is REJECTED by the
    Bedrock API at runtime ('output_config.format: Extra inputs are not permitted'). The metadata is
    therefore WRONG for the shape litellm sends, so the gate must NOT route Bedrock Claude to
    json_schema; the proven forced-tool path works today. Scoped to Claude (the only Bedrock family we
    default to) so a non-Claude Bedrock model that genuinely supports a response schema is unaffected;
    any residual wrong-shape 400 is still caught by complete_structured's runtime auto-fallback."""
    return _provider_of(model) in ("bedrock", "bedrock_mantle") and "claude" in model.lower()


def structured_output_mode(model: str, *, override: str | None = None) -> str:
    """Return "json_schema" | "function" for a resolved litellm model id.

    An explicit `override` ("json_schema" | "function") WINS over the gate — the lever that lets an
    A/B evaluation compare the two shapes on the SAME model (hold everything else fixed), and an
    operator escape hatch if litellm's metadata is ever wrong for an id. Any other override value is
    ignored (falls through to the gate).

    Otherwise: OpenAI (and bare ids) → always "json_schema" (fix 1: never route OpenAI to
    forced-tools, which 400s on the reasoning family and for uncatalogued future ids). Every other
    provider consults litellm's response-schema capability flag and safe-defaults to "function"
    (today's behavior) when unknown or when the lookup throws."""
    if override in ("json_schema", "function"):
        return override
    if _provider_of(model) == "openai":
        return "json_schema"
    if _is_bedrock_claude(model):
        # BUG-1: litellm's Bedrock json_schema shape (`output_config`) is rejected by Bedrock at
        # runtime despite supports_response_schema=True — route straight to the proven forced-tool
        # path so a stock Bedrock deploy ingests out-of-the-box (no wasted 400 + fallback per call).
        return "function"
    try:
        return "json_schema" if _supports_response_schema(model) else "function"
    except Exception:  # noqa: BLE001 — a flaky metadata lookup must never break dispatch
        return "function"   # safe default = today's proven forced-tool behavior
