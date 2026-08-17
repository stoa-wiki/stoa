"""The shared BYO guiding-estimate price map, now engine-owned (`stoa.pricing`).

A LABELED $ estimate from a public-list-price map WE maintain — a guiding estimate, NEVER billed truth
(the count-based cap in human "questions" is the enforced truth). Moved into the engine so BOTH editions
price the SAME token data through the SAME map (managed re-exports these). These tests pin the map."""
from stoa.pricing import (
    estimate_range_usd,
    estimate_usd,
    modeled_question_band_usd,
    price_for,
)


def test_price_for_known_unknown_and_none():
    assert price_for("openai/gpt-4o") == (2.5, 10.0)
    assert price_for("nope/does-not-exist") is None
    assert price_for(None) is None


def test_estimate_usd_known_model_point_and_unknown_none():
    # 1M input @ $2.5 + 1M output @ $10 = $12.50 for a known model row.
    assert estimate_usd(1_000_000, 1_000_000, "openai/gpt-4o") == 12.5
    # Unknown model → None (the caller folds it into the fallback RANGE, never a false-precise number).
    assert estimate_usd(1000, 200, "unknown/model") is None


def test_estimate_range_known_model_is_a_tight_point():
    low, high = estimate_range_usd([(1_000_000, 0, "openai/gpt-4o")])
    assert low == high == 2.5


def test_estimate_range_unknown_model_widens_honestly():
    # An unknown model contributes the cheap figure to low + the strong figure to high (a widened band).
    low, high = estimate_range_usd([(1_000_000, 0, "unknown/model")])
    assert low < high
    assert low == 0.15 and high == 3.0


def test_modeled_question_band_is_positive_low_le_high():
    low, high = modeled_question_band_usd()
    assert 0 < low <= high
