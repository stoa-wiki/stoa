"""Per-embedder threshold auto-calibration (stoa/calibration.py).

TDD on SYNTHETIC controlled-geometry vectors first (no real embedder, no DB): prove the
distribution-based derivation reproduces the shipped Titan values from an injected
Titan-like distribution, and that the edge cases (overlapping bands, empty/degenerate embeddings)
degrade to a safe conservative fallback rather than crashing.

The real-embedder consistency check (bge-small reproduces its baked table entry) lives at the bottom,
gated on the optional `fastembed` extra being importable.
"""
from __future__ import annotations

import math

import pytest

from stoa import calibration as cal


# ── synthetic controlled geometry ───────────────────────────────────────────────────────────────────
DIM = 256


def _basis(idx: int) -> list[float]:
    v = [0.0] * DIM
    v[idx] = 1.0
    return v


def _vec_at_sim(base_idx: int, off_idx: int, sim: float) -> list[float]:
    """A unit vector whose cosine SIMILARITY to _basis(base_idx) is exactly `sim`."""
    cos = sim
    sin = math.sqrt(max(0.0, 1.0 - cos * cos))
    v = [0.0] * DIM
    v[base_idx] = cos
    v[off_idx] = sin
    return v


def _controlled(syn_sims, unrel_sims, contra_dists, compat_dists, seed_dists=None):
    """Build a (ProbeSet, embed_fn) pair that reproduces the given per-pair sims/distances EXACTLY.

    Each pair gets a disjoint (base, off) dim so pairs never interfere; every probe string is unique.
    `seed_dists` (optional) supplies the paraphrase->entity-name DISTANCES for the seed_pairs category
    (the G1 seed ceiling); omit it to leave seed_pairs empty (the no-seed-signal path).
    Returns the probe set plus an embed_fn keyed on the generated strings."""
    vectors: dict[str, list[float]] = {}
    syn = []
    unrel = []
    contra = []
    compat = []
    seed = []
    k = 0

    def _pair(prefix, i, sim):
        nonlocal k
        a, b = f"{prefix}_a_{i}", f"{prefix}_b_{i}"
        base, off = 2 * k, 2 * k + 1
        vectors[a] = _basis(base)
        vectors[b] = _vec_at_sim(base, off, sim)
        k += 1
        return (a, b)

    for i, s in enumerate(syn_sims):
        syn.append(_pair("syn", i, s))
    for i, s in enumerate(unrel_sims):
        unrel.append(_pair("unr", i, s))
    for i, d in enumerate(contra_dists):
        contra.append(_pair("con", i, 1.0 - d))   # distance = 1 - sim
    for i, d in enumerate(compat_dists):
        compat.append(_pair("cmp", i, 1.0 - d))
    for i, d in enumerate(seed_dists or []):
        seed.append(_pair("seed", i, 1.0 - d))     # distance = 1 - sim

    probe = cal.ProbeSet(synonym_pairs=syn, unrelated_pairs=unrel,
                         contradiction_pairs=contra, compatible_pairs=compat,
                         seed_pairs=seed)

    def embed_fn(text: str):
        return vectors.get(text)

    return probe, embed_fn


# A Titan-like distribution engineered to reproduce the shipped anchors (suggest_sim≈0.18,
# contradiction_max_distance≈0.80). SYN band 0.14–0.46; the novel/unrelated band tops out so its
# 90th-percentile sits at ~0.18; contradiction distances top at 0.77 with a high unrelated-distance
# floor so the derived ceiling lands at 0.77 + 0.03 margin = 0.80.
_TITAN_SYN = [0.14, 0.18, 0.20, 0.22, 0.25, 0.28, 0.30, 0.33, 0.36, 0.40, 0.43, 0.46]
_TITAN_UNREL = [0.02, 0.04, 0.06, 0.08, 0.10, 0.12, 0.13, 0.14, 0.15, 0.16, 0.17, 0.19]
_TITAN_CONTRA_D = [0.02, 0.05, 0.10, 0.15, 0.20, 0.30, 0.40, 0.50, 0.58, 0.60, 0.70, 0.77]
_TITAN_COMPAT_D = [0.12, 0.20, 0.28, 0.35, 0.40, 0.48, 0.52, 0.55]


def test_derivation_reproduces_titan_like_anchors():
    probe, embed_fn = _controlled(_TITAN_SYN, _TITAN_UNREL, _TITAN_CONTRA_D, _TITAN_COMPAT_D)
    ct = cal.calibrate_thresholds(embed_fn, probe=probe)
    assert ct is not None
    # The two shipped anchors validated, within tolerance.
    assert ct.suggest_sim == pytest.approx(0.18, abs=0.02)
    assert ct.contradiction_max_distance == pytest.approx(0.80, abs=0.02)
    # high_sim is the SYN 90th-percentile clamped to [suggest_sim, 0.99].
    assert ct.suggest_sim <= ct.high_sim <= 0.99
    assert isinstance(ct.separable, bool)


def test_derivation_keeps_recall_at_least_080():
    probe, embed_fn = _controlled(_TITAN_SYN, _TITAN_UNREL, _TITAN_CONTRA_D, _TITAN_COMPAT_D)
    ct = cal.calibrate_thresholds(embed_fn, probe=probe)
    recall = sum(1 for s in _TITAN_SYN if s >= ct.suggest_sim) / len(_TITAN_SYN)
    assert recall >= 0.80


def test_suggest_sim_biases_recall_and_rejects_unrelated():
    """The chosen suggest_sim rejects >=90% of the unrelated band by construction."""
    probe, embed_fn = _controlled(_TITAN_SYN, _TITAN_UNREL, _TITAN_CONTRA_D, _TITAN_COMPAT_D)
    ct = cal.calibrate_thresholds(embed_fn, probe=probe)
    rejection = sum(1 for u in _TITAN_UNREL if u < ct.suggest_sim) / len(_TITAN_UNREL)
    assert rejection >= 0.90


def test_contradiction_ceiling_clears_every_probe_contradiction():
    """The derived ceiling must sit at/above the farthest genuine contradiction (never skip one)."""
    probe, embed_fn = _controlled(_TITAN_SYN, _TITAN_UNREL, _TITAN_CONTRA_D, _TITAN_COMPAT_D)
    ct = cal.calibrate_thresholds(embed_fn, probe=probe)
    assert ct.contradiction_max_distance >= max(_TITAN_CONTRA_D)


def test_overlapping_bands_do_not_crash_and_clamp():
    """When SYN and UNREL fully overlap (no separating threshold), derivation must not crash and the
    result stays within the clamp bounds."""
    probe, embed_fn = _controlled([0.5] * 6, [0.5] * 6, [0.5] * 6, [0.5] * 4)
    ct = cal.calibrate_thresholds(embed_fn, probe=probe)
    assert ct is not None
    assert 0.02 <= ct.suggest_sim <= 0.98
    assert 0.05 <= ct.contradiction_max_distance <= 1.95


def test_empty_probe_returns_none():
    probe = cal.ProbeSet(synonym_pairs=[], unrelated_pairs=[], contradiction_pairs=[],
                         compatible_pairs=[])
    assert cal.calibrate_thresholds(lambda t: _basis(0), probe=probe) is None


def test_degenerate_none_embeddings_returns_none():
    probe, _ = _controlled(_TITAN_SYN, _TITAN_UNREL, _TITAN_CONTRA_D, _TITAN_COMPAT_D)
    assert cal.calibrate_thresholds(lambda t: None, probe=probe) is None


def test_degenerate_zero_vectors_returns_none():
    probe, _ = _controlled(_TITAN_SYN, _TITAN_UNREL, _TITAN_CONTRA_D, _TITAN_COMPAT_D)
    assert cal.calibrate_thresholds(lambda t: [0.0] * DIM, probe=probe) is None


def test_embed_fn_raising_is_swallowed_returns_none():
    def boom(text):
        raise RuntimeError("embedder unreachable")

    probe, _ = _controlled(_TITAN_SYN, _TITAN_UNREL, _TITAN_CONTRA_D, _TITAN_COMPAT_D)
    # calibrate_thresholds is best-effort; a raising embedder must not propagate.
    assert cal.calibrate_thresholds(boom, probe=probe) is None


# ── the 4th threshold: seed_max_distance (G1 vector node-seed ceiling), DISTANCE space ────────────────
def test_derivation_seed_max_distance_titan_like():
    # Titan-like paraphrase->name band (tight): seed distances top at 0.20; the clearly-unrelated tail
    # sits far enough that the derived ceiling lands at ~0.25 (the shipped Titan seed default).
    seed_dists = [0.10, 0.14, 0.18, 0.20]
    unrel_sims = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30]   # unrel_d min = 0.70
    probe, embed_fn = _controlled(_TITAN_SYN, unrel_sims, _TITAN_CONTRA_D, _TITAN_COMPAT_D,
                                  seed_dists=seed_dists)
    ct = cal.calibrate_thresholds(embed_fn, probe=probe)
    assert ct is not None
    assert ct.seed_max_distance == pytest.approx(0.25, abs=0.02)
    assert "seed_max_distance" in ct.to_dict()


def test_derivation_seed_max_distance_hot_embedder_captures_paraphrase_band():
    # A "hot" bge-small-like embedder: paraphrases land FAR (0.32–0.44 distance). The derived ceiling
    # must be looser than Titan's 0.25 and cover the whole paraphrase band, so G1 fires there too.
    seed_dists = [0.32, 0.36, 0.40, 0.44]
    unrel_sims = [0.35, 0.40, 0.45]                     # unrel_d min = 0.55
    probe, embed_fn = _controlled(_TITAN_SYN, unrel_sims, _TITAN_CONTRA_D, _TITAN_COMPAT_D,
                                  seed_dists=seed_dists)
    ct = cal.calibrate_thresholds(embed_fn, probe=probe)
    assert ct.seed_max_distance >= 0.44                 # captures the 0.32–0.44 paraphrase band
    assert ct.seed_max_distance > 0.25                  # looser than the Titan default
    assert ct.seed_max_distance <= 0.60                 # within the sane clamp


def test_derivation_seed_max_distance_none_when_no_seed_signal():
    # No seed_pairs (or none embeddable) → the field is absent/None so the caller falls back to
    # Settings — but the OTHER three thresholds still derive (calibration is not failed wholesale).
    probe, embed_fn = _controlled(_TITAN_SYN, _TITAN_UNREL, _TITAN_CONTRA_D, _TITAN_COMPAT_D)
    ct = cal.calibrate_thresholds(embed_fn, probe=probe)
    assert ct is not None
    assert ct.seed_max_distance is None
    assert "seed_max_distance" not in ct.to_dict()
    assert ct.suggest_sim == pytest.approx(0.18, abs=0.02)          # the other three still derive
    assert ct.contradiction_max_distance == pytest.approx(0.80, abs=0.02)


def test_derivation_seed_max_distance_saturation_none_and_lower_clamp():
    # A band that spills PAST the safe 0.60 upper clamp (an embedder too weak for G1 seeding — e.g.
    # text-embedding-3-small's real 0.49–0.74 band) → None, so the caller keeps the conservative Settings
    # default rather than loosening the seed ceiling into noise for a marginal recall gain.
    hi = _controlled(_TITAN_SYN, _TITAN_UNREL, _TITAN_CONTRA_D, _TITAN_COMPAT_D,
                     seed_dists=[0.85, 0.90, 0.95])
    ct_hi = cal.calibrate_thresholds(hi[1], probe=hi[0])
    assert ct_hi.seed_max_distance is None
    assert "seed_max_distance" not in ct_hi.to_dict()
    assert 0.02 <= ct_hi.suggest_sim <= 0.98            # calibration is NOT failed wholesale
    # A cleanly-capturable-but-tiny band clamps up to the 0.15 lower bound (still derived, not None).
    lo = _controlled(_TITAN_SYN, _TITAN_UNREL, _TITAN_CONTRA_D, _TITAN_COMPAT_D,
                     seed_dists=[0.01, 0.02])
    assert cal.calibrate_thresholds(lo[1], probe=lo[0]).seed_max_distance == 0.15


# ── the pre-baked table + resolve dispatch ───────────────────────────────────────────────────────────
def test_titan_table_entry_is_pinned_to_shipped_values():
    entry = cal._CALIBRATION_TABLE["amazon.titan-embed-text-v2:0"]
    assert entry == {"suggest_sim": 0.18, "high_sim": 0.92,
                     "contradiction_max_distance": 0.80, "seed_max_distance": 0.25,
                     "separable": False}


def test_openai_seed_max_distance_pinned_conservative():
    # PINNED to the safe 0.25 (Settings default), informed by the real probe: OpenAI
    # text-embedding-3-small's paraphrase->name band (0.49–0.74, median 0.64) saturates the 0.60 clamp
    # → the derivation returns None, so OpenAI keeps the conservative seed default rather than an
    # unsafely-loose ceiling. G1 substring-seeding still works; vector-seeding is a weak-spot here.
    assert cal._CALIBRATION_TABLE["text-embedding-3-small"]["seed_max_distance"] == 0.25


def test_resolve_table_first_never_calls_embed_fn():
    calls = []

    def spy(text):
        calls.append(text)
        raise AssertionError("embed_fn must not be called for a table-known model")

    got = cal.resolve_calibration("amazon.titan-embed-text-v2:0", spy)
    assert got == cal._CALIBRATION_TABLE["amazon.titan-embed-text-v2:0"]
    assert calls == []


def test_resolve_normalizes_provider_prefix():
    # The stored brain.embed_model_id carries the litellm "provider/" prefix; the table is keyed bare.
    got = cal.resolve_calibration("bedrock/amazon.titan-embed-text-v2:0", lambda t: _basis(0))
    assert got == cal._CALIBRATION_TABLE["amazon.titan-embed-text-v2:0"]
    got_oai = cal.resolve_calibration("openai/text-embedding-3-small", lambda t: _basis(0))
    assert got_oai == cal._CALIBRATION_TABLE["text-embedding-3-small"]


def test_resolve_local_bge_key_is_not_stripped():
    got = cal.resolve_calibration("local/bge-small-en-v1.5", lambda t: _basis(0))
    assert got == cal._CALIBRATION_TABLE["local/bge-small-en-v1.5"]


def test_resolve_probe_fallback_for_unknown_model():
    probe, embed_fn = _controlled(_TITAN_SYN, _TITAN_UNREL, _TITAN_CONTRA_D, _TITAN_COMPAT_D)
    # monkeypatch the module probe so resolve uses the controlled geometry
    saved = cal._PROBE
    try:
        cal._PROBE = probe
        got = cal.resolve_calibration("some/unknown-embedder-v9", embed_fn)
    finally:
        cal._PROBE = saved
    assert got is not None
    assert got["suggest_sim"] == pytest.approx(0.18, abs=0.02)
    assert set(got) == {"suggest_sim", "high_sim", "contradiction_max_distance", "separable"}


def test_resolve_best_effort_none_when_probe_degenerate():
    assert cal.resolve_calibration("some/unknown-embedder-v9", lambda t: None) is None


def test_resolve_best_effort_none_when_embed_fn_raises():
    def boom(text):
        raise RuntimeError("down")

    assert cal.resolve_calibration("some/unknown-embedder-v9", boom) is None


# ── per-brain override / fallback resolver ───────────────────────────────────────────────────────────
class _FakeBrain:
    def __init__(self, calibrated_thresholds):
        self.calibrated_thresholds = calibrated_thresholds


class _FakeSettings:
    vocab_merge_suggest_min_similarity = 0.18
    reconcile_contradiction_max_distance = 0.80
    retrieval_seed_max_distance = 0.25


def test_resolve_brain_thresholds_uses_calibrated_override():
    brain = _FakeBrain({"suggest_sim": 0.42, "high_sim": 0.71,
                        "contradiction_max_distance": 1.10, "seed_max_distance": 0.45,
                        "separable": True})
    suggest, high, contra, seed = cal.resolve_brain_thresholds(brain, _FakeSettings())
    assert (suggest, high, contra, seed) == (0.42, 0.71, 1.10, 0.45)


def test_resolve_brain_thresholds_falls_back_to_settings_when_null():
    from stoa.vocab import HIGH_SIM
    for brain in (_FakeBrain(None), None):
        suggest, high, contra, seed = cal.resolve_brain_thresholds(brain, _FakeSettings())
        assert suggest == 0.18
        assert high == HIGH_SIM
        assert contra == 0.80
        assert seed == 0.25                             # Settings.retrieval_seed_max_distance


def test_resolve_brain_thresholds_partial_dict_falls_back_per_key():
    from stoa.vocab import HIGH_SIM
    brain = _FakeBrain({"suggest_sim": 0.30})   # only suggest present
    suggest, high, contra, seed = cal.resolve_brain_thresholds(brain, _FakeSettings())
    assert suggest == 0.30
    assert high == HIGH_SIM
    assert contra == 0.80
    assert seed == 0.25                                 # seed_max_distance absent → Settings


def test_resolve_brain_thresholds_seed_only_override():
    # A brain calibrated for a hot embedder overrides ONLY the seed ceiling; the rest fall back.
    from stoa.vocab import HIGH_SIM
    brain = _FakeBrain({"seed_max_distance": 0.4956})
    suggest, high, contra, seed = cal.resolve_brain_thresholds(brain, _FakeSettings())
    assert (suggest, high, contra, seed) == (0.18, HIGH_SIM, 0.80, 0.4956)


def test_resolve_brain_thresholds_malformed_value_falls_back_safely_not_crash():
    # A malformed calibrated_thresholds (non-dict, or non-numeric/NaN/inf values — from a direct DB write,
    # a bug, or a future migration) must degrade PER KEY to Settings, never crash ingest (read on every
    # commit), and never yield a non-finite ceiling that would silently skip every contradiction check.
    from stoa.vocab import HIGH_SIM
    for bad in ([0.5, 0.7, 0.4], "0.5", 7, True,
                {"suggest_sim": "abc"}, {"high_sim": [1, 2]},
                {"contradiction_max_distance": {"x": 1}},
                {"contradiction_max_distance": "-inf"}, {"suggest_sim": "nan"},
                {"seed_max_distance": "nan"}, {"seed_max_distance": [1, 2]},
                {"seed_max_distance": "inf"}):
        suggest, high, contra, seed = cal.resolve_brain_thresholds(_FakeBrain(bad), _FakeSettings())
        assert (suggest, high, contra, seed) == (0.18, HIGH_SIM, 0.80, 0.25), bad


def test_resolve_brain_thresholds_clamps_out_of_range_values():
    # Well-formed-but-unsafe finite values (only reachable via a direct DB write) are clamped to the same
    # ranges the derivation guarantees — a 0.0/negative ceiling can NEVER skip every contradiction pair,
    # and a huge/negative seed ceiling can never widen the G1 seed step unsafely.
    brain = _FakeBrain({"suggest_sim": 1.5, "high_sim": 5.0, "contradiction_max_distance": 0.0,
                        "seed_max_distance": 9.9})
    suggest, high, contra, seed = cal.resolve_brain_thresholds(brain, _FakeSettings())
    assert suggest == 0.98            # clamped from 1.5 into [0.02, 0.98]
    assert contra == 0.05             # clamped from 0.0 into [0.05, 1.95] — never skips all pairs
    assert seed == 1.95               # clamped from 9.9 into [0.05, 1.95]
    assert suggest <= high <= 0.99    # high clamped into [suggest, 0.99]
    neg = _FakeBrain({"contradiction_max_distance": -3.0, "seed_max_distance": -1.0})
    r = cal.resolve_brain_thresholds(neg, _FakeSettings())
    assert r[2] == 0.05
    assert r[3] == 0.05               # negative seed ceiling clamped up into range


# ── calibration_for_new_brain: the gated best-effort creation helper ─────────────────────────────────
class _ProvSettings:
    def __init__(self, provider):
        self.llm_provider = provider


def test_calibration_for_new_brain_none_for_fake_provider():
    def spy(text):
        raise AssertionError("fake provider must not probe")

    assert cal.calibration_for_new_brain(_ProvSettings("fake"),
                                         "fake-embedding", spy) is None


def test_calibration_for_new_brain_none_for_empty_model():
    assert cal.calibration_for_new_brain(_ProvSettings("bedrock"), "", lambda t: _basis(0)) is None


def test_calibration_for_new_brain_table_hit_no_probe():
    def spy(text):
        raise AssertionError("table-known model must not probe")

    got = cal.calibration_for_new_brain(_ProvSettings("bedrock"),
                                        "bedrock/amazon.titan-embed-text-v2:0", spy)
    assert got == cal._CALIBRATION_TABLE["amazon.titan-embed-text-v2:0"]


def test_calibration_for_new_brain_swallows_probe_failure():
    def boom(text):
        raise RuntimeError("embedder down at seed")

    assert cal.calibration_for_new_brain(_ProvSettings("openai"),
                                         "some/unknown-embedder", boom) is None


# ── the baked probe set is self-contained (no eval/ yaml at runtime) ──────────────────────────────────
def test_probe_set_categories_are_populated_constants():
    p = cal._PROBE
    assert len(p.synonym_pairs) >= 10
    assert len(p.unrelated_pairs) >= 10
    assert len(p.contradiction_pairs) >= 12
    assert len(p.compatible_pairs) >= 6
    assert len(p.seed_pairs) >= 12       # the G1 paraphrase->entity-name seed probe (§ seed extension)
    # every entry is a 2-tuple of non-empty strings
    for group in (p.synonym_pairs, p.unrelated_pairs, p.contradiction_pairs, p.compatible_pairs,
                  p.seed_pairs):
        for a, b in group:
            assert isinstance(a, str) and a and isinstance(b, str) and b


# ── real-embedder consistency: bge-small reproduces its baked table entry (free/local) ────────────────
def _fastembed_available() -> bool:
    import importlib.util
    return importlib.util.find_spec("fastembed") is not None


@pytest.mark.skipif(not _fastembed_available(), reason="needs the optional embedder-local extra")
def test_probe_on_bge_small_reproduces_table_entry():
    from stoa.providers.local_embedder import get_local_embedder

    embed_fn = get_local_embedder("local/bge-small-en-v1.5").embed
    ct = cal.calibrate_thresholds(embed_fn)   # runs the BAKED probe through the real local embedder
    assert ct is not None
    entry = cal._CALIBRATION_TABLE["local/bge-small-en-v1.5"]
    # The table entry is EXACTLY what the probe yields on bge-small (consistency guarantee).
    assert ct.suggest_sim == pytest.approx(entry["suggest_sim"], abs=0.02)
    assert ct.high_sim == pytest.approx(entry["high_sim"], abs=0.02)
    assert ct.contradiction_max_distance == pytest.approx(entry["contradiction_max_distance"], abs=0.02)
    assert ct.separable == entry["separable"]
    # the 4th threshold: the G1 seed ceiling the probe derives on bge-small (≈0.50, looser than the
    # Titan 0.25 default — the exact per-embedder rescale that makes synonym node-seeding fire here).
    assert ct.seed_max_distance == pytest.approx(entry["seed_max_distance"], abs=0.02)
