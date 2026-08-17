"""The shared BYO guiding-estimate price map (engine-owned).

The engine has NO price table on the hot path — `eval.usage.estimate_cost_usd(totals, input_per_mtok=,
output_per_mtok=)` takes prices as ARGS (the derived dollar view is NEVER the gate). So any dollar figure
a meter shows is an ESTIMATE computed from a `model_id → (input $/Mtok, output $/Mtok)` map WE maintain
here. It is a *guiding estimate*, explicitly labeled, not a bill: the human unit ("questions") is the
truth a self-hoster reads and a managed cap enforces; the dollars are context.

The engine owns this map so BOTH editions price the SAME `usage_events` token data through the SAME map:
a free self-hoster's usage view and a paid tenant's account meter compute cost identically, and a
free→paid conversion changes nothing about how cost is estimated. The managed edition re-exports these
and keeps its own exact price map (the one place dollars are exact) on top.

WHY a map WE own (not the provider's live price): a pre-call/one-shot estimate must be deterministic and
offline. These are public list prices (per 1M tokens, USD) captured 2026-07; they DRIFT — a small,
obvious maintenance surface, and mislabelling a number here only mis-estimates a displayed range, never
mis-bills or mis-caps (the cap is a count). An UNKNOWN model → no point estimate (None), never a
guessed/zero number that would look authoritative.
"""
from __future__ import annotations

# model_id (as stamped on UsageRecord.model_id) → (input $/Mtok, output $/Mtok). PUBLIC LIST PRICES,
# USD per 1M tokens, captured 2026-07. A GUIDING ESTIMATE ONLY (see the module docstring). Keys match the
# provider-prefixed ids the engine stamps (litellm-style). Extend as models are added; keep it small.
_PRICE_PER_MTOK: dict[str, tuple[float, float]] = {
    # OpenAI
    "openai/gpt-4o": (2.5, 10.0),
    "openai/gpt-4o-mini": (0.15, 0.6),
    # Anthropic (Claude)
    "anthropic/claude-3-5-sonnet": (3.0, 15.0),
    "anthropic/claude-3-5-haiku": (0.8, 4.0),
    # Amazon Bedrock (Titan embeddings ≈ free; Claude-on-Bedrock mirrors Anthropic list)
    "bedrock/amazon.titan-embed-text-v2:0": (0.02, 0.0),
    "bedrock/anthropic.claude-3-5-sonnet": (3.0, 15.0),
}

# A conservative FALLBACK band (input, output $/Mtok) used ONLY to widen a range when a model_id is
# unknown but we still want to show "roughly this much" — used by the RANGE estimate, never as a precise
# per-model number. Chosen to bracket the common mid-tier models above.
_FALLBACK_LOW = (0.15, 0.6)     # a cheap model (gpt-4o-mini-ish)
_FALLBACK_HIGH = (3.0, 15.0)    # a strong model (sonnet-ish)

# A MODELED question for the per-question estimate when a subject has NO usage yet this period — so a cap
# editor / a fresh meter can still project a dollar band. ~1500 input + ~500 output tokens is a typical
# RAG answer (retrieved context + a short synthesis); priced through the fallback band (unknown model_id)
# so it honestly widens rather than pretending precision. A GUIDING estimate, never a bill.
MODELED_QUESTION_INPUT_TOKENS = 1500
MODELED_QUESTION_OUTPUT_TOKENS = 500


def price_for(model_id: str | None) -> "tuple[float, float] | None":
    """The (input, output) $/Mtok for a known model_id, or None if unknown/None (no guessed price)."""
    if not model_id:
        return None
    return _PRICE_PER_MTOK.get(model_id)


def estimate_usd(input_tokens: int, output_tokens: int, model_id: str | None) -> "float | None":
    """A single-point guiding $ estimate for one (input, output) token pair on `model_id`. None when the
    model is unknown (the caller then folds it into the fallback RANGE instead of a false-precise number)."""
    price = price_for(model_id)
    if price is None:
        return None
    in_mtok, out_mtok = price
    return (input_tokens / 1e6) * in_mtok + (output_tokens / 1e6) * out_mtok


def estimate_range_usd(rows: list[tuple[int, int, str | None]]) -> tuple[float, float]:
    """A LABELED $ estimate RANGE (low, high) over metered rows `[(input_tokens, output_tokens, model_id)]`.

    Known-model rows contribute their exact point estimate to BOTH ends; unknown-model rows contribute the
    cheap-model figure to the low end and the strong-model figure to the high end (so an unknown model
    widens the band honestly rather than vanishing or pretending precision). The result is a guiding
    range, never a bill."""
    low = high = 0.0
    for inp, out, model_id in rows:
        point = estimate_usd(inp, out, model_id)
        if point is not None:
            low += point
            high += point
        else:
            low += (inp / 1e6) * _FALLBACK_LOW[0] + (out / 1e6) * _FALLBACK_LOW[1]
            high += (inp / 1e6) * _FALLBACK_HIGH[0] + (out / 1e6) * _FALLBACK_HIGH[1]
    return round(low, 4), round(high, 4)


def modeled_question_band_usd() -> tuple[float, float]:
    """The (low, high) guiding $ band for ONE MODELED question (the fallback used when a subject/instance
    has no usage yet this period). Priced through the fallback band (unknown model_id) so it honestly
    widens; rounded to 6dp for a per-question figure a caller multiplies by a chosen limit. A guiding
    estimate, NEVER a bill."""
    low, high = estimate_range_usd(
        [(MODELED_QUESTION_INPUT_TOKENS, MODELED_QUESTION_OUTPUT_TOKENS, None)])
    return round(low, 6), round(high, 6)
