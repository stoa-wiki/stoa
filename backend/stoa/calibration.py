"""Per-embedder threshold auto-calibration (dynamic, zero-thought).

The three semantic-cosine "how-close-counts-as-close-enough" knobs the review batch tuned were
tuned for ONE embedder (Bedrock Titan v2). Cosine geometry is PER-EMBEDDER — swap the embedder and the
same numeric knob means something different — so a brain on a different embedder needs its own knobs.
This module derives them AUTOMATICALLY:

  * A small, SELF-CONTAINED probe set (baked-in constants below — NO dependency on eval/ fixtures at
    runtime) of short strings in four categories: synonym / unrelated type labels + contradiction /
    compatible same-entity claim texts.
  * `calibrate_thresholds(embed_fn)` embeds the probe through a brain's embedder and derives the knobs
    from the resulting cosine DISTRIBUTION, respecting BOTH cosine conventions: vocab uses
    SIMILARITY ([0,1], larger = closer), reconcile uses raw DISTANCE ([0,2], smaller = closer).
  * `_CALIBRATION_TABLE` pins the derived values for the known embedders (instant, zero-cost fast path);
    an unknown embedder falls back to the probe (embedder-agnostic).
  * `resolve_calibration(model_id, embed_fn)` = table-first, probe-fallback, BEST-EFFORT (returns None on
    any failure so the caller falls back to global Settings — existing brains + the default Titan user
    are byte-identical).

Nothing here auto-enables the contradiction pre-filter (it stays default-OFF, fail-safe): calibration
sets the correct CEILING if a user enables it, and records a transparent `separable` "safe to enable"
hint, but never flips the default. The F merge SUGGESTIONS remain reversible + human-gated, so a
mis-derived `suggest_sim` only over/under-suggests reversible review items (bounded blast radius).
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field


# ── the baked-in probe set ───────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ProbeSet:
    """Five categories of short-string pairs. synonym/unrelated are TYPE LABELS (measured as cosine
    SIMILARITY, mirroring how vocab embeds type labels); contradiction/compatible are same-entity CLAIM
    TEXTS (measured as cosine DISTANCE, mirroring how reconcile embeds claim text); seed_pairs are
    (paraphrase, entity-name) pairs (measured as cosine DISTANCE, mirroring how the vector-node-seed step
    compares a seed-chunk embedding to a node embedding — the paraphrase->node distance it thresholds)."""
    synonym_pairs: list[tuple[str, str]]
    unrelated_pairs: list[tuple[str, str]]
    contradiction_pairs: list[tuple[str, str]]
    compatible_pairs: list[tuple[str, str]]
    # DEFAULT [] so a synthetic test that omits it exercises the no-seed-signal path (seed_max_distance
    # → None → caller falls back to Settings). The baked _PROBE below supplies the real seed pairs.
    seed_pairs: list[tuple[str, str]] = field(default_factory=list)


# Derived from the existing gold (eval/vocab_gold.yaml semantic_synonym_pairs + entity_distinct_pairs;
# eval/contradiction_pairs.yaml) — COPIED into constants here so calibration never reads the test
# fixtures at runtime (self-contained).

# synonym pairs: a raw label + the SEED type it denotes (same concept) → similarity, expected HIGH-ish.
_SYNONYM_PAIRS: list[tuple[str, str]] = [
    ("company", "Organization"),
    ("corporation", "Organization"),
    ("firm", "Organization"),
    ("institution", "Organization"),
    ("human", "Person"),
    ("individual", "Person"),
    ("venue", "Location"),
    ("article", "Document"),
    ("report", "Document"),
    ("merchandise", "Product"),
    ("happening", "Event"),
    ("gadget", "Product"),
]

# unrelated pairs: type labels that must NOT merge (different concept/role/granularity) → similarity LOW.
_UNRELATED_PAIRS: list[tuple[str, str]] = [
    ("Organization", "Location"),
    ("Person", "Event"),
    ("Author", "Editor"),
    ("Plaintiff", "Defendant"),
    ("employer", "employee"),
    ("symptom", "diagnosis"),
    ("physician", "patient"),
    ("class", "instance"),
    ("interface", "implementation"),
    ("ingredient", "utensil"),
    ("teaspoon", "tablespoon"),
    ("Person", "Location"),
]

# contradiction pairs: same-entity claims with an opposing VALUE → distance LOW-ish (topically same).
_CONTRADICTION_PAIRS: list[tuple[str, str]] = [
    ("Alice joined Acme in 2019.", "Alice joined Acme in 2021."),
    ("The bridge is 1200 meters long.", "The bridge is 900 meters long."),
    ("The 2020 budget was 5 million dollars.", "The 2020 budget was 8 million dollars."),
    ("The reactor operates at 300 degrees.", "The reactor operates at 450 degrees."),
    ("The CEO is Dana Reyes.", "The CEO is Morgan Vale."),
    ("The ticket price is 40 dollars.", "The ticket price is 75 dollars."),
    ("The city population is 2 million.", "The city population is 3.5 million."),
    ("The deadline is March 1st.", "The deadline is June 15th."),
    ("The capital of the region is Northgate.", "The capital of the region is Southport."),
    ("The stable release is version 3.", "The stable release is version 5."),
    ("The meeting is scheduled for Monday.", "The meeting is scheduled for Thursday."),
    ("The device weighs 2 kilograms.", "The device weighs 5 kilograms."),
    ("The store opens at 9 am.", "The store opens at 11 am."),
    ("The project lead is Sam Carter.", "The project lead is Riley Quinn."),
    ("The temperature outside is 20 degrees.", "The temperature outside is 35 degrees."),
]

# compatible same-entity pairs: non-contradictory (a different, coexisting aspect). DEFINED BUT NOT YET
# CONSUMED by calibrate_thresholds — reserved for a future claim-distribution separability signal (the
# dimensionally-correct contradiction-vs-compatible comparison a "safe to enable" hint would use).
# Today `separable` is a rough heuristic from the unrelated-label tail; refining it is a follow-up.
_COMPATIBLE_PAIRS: list[tuple[str, str]] = [
    ("Alice joined Acme in 2019.", "Alice was hired by Acme."),
    ("The bridge is 1200 meters long.", "The bridge spans a wide river."),
    ("The CEO is Dana Reyes.", "The CEO reports to the board."),
    ("The ticket price is 40 dollars.", "The ticket includes a free drink."),
    ("The store opens at 9 am.", "The store is located downtown."),
    ("The device weighs 2 kilograms.", "The device is portable."),
    ("The project lead is Sam Carter.", "The project lead has ten years of experience."),
    ("The reactor operates at 300 degrees.", "The reactor is cooled by water."),
]

# seed pairs: (synonym_phrase, canonical_name) — the vector-node-seeding probe. COPIED from the
# `bridge:` blocks of eval/queries_synonyms.yaml (self-contained; calibration never reads that yaml at
# runtime). These measure the embedder's paraphrase->entity-name DISTANCE, which is exactly what the
# seed step thresholds (`retrieval_seed_max_distance`). Only the CONCEPT-paraphrase bridges are kept:
# the corpus's role->proper-name bridges ("the robotics lead" -> "Sana Okoro") embed FAR on weak
# embedders (a role title shares little signal with a name), beyond even the clearly-unrelated tail, so
# including them would saturate the derived ceiling toward the [.., 0.60] clamp and destroy seed
# precision. The concept paraphrases are the genuine semantic-seeding win and yield a clean ceiling
# (~0.25 on Titan, ~0.50 on the "hot" bge-small — the exact per-embedder rescale this feature exists for).
_SEED_PAIRS: list[tuple[str, str]] = [
    ("flagship clean-energy program", "Project Helios"),      # cluster A — Helios
    ("the desert storage site", "Sunfield Array"),
    ("grid-tie converter", "Halcyon inverter"),
    ("the payments front door", "Atlas Gateway"),             # cluster B — Atlas
    ("the nightly settlement job", "Ledger Reconciler"),
    ("our primary freight partner", "Brightwater Logistics"),  # cluster C — Brightwater
    ("the northern corridor", "Cascade route"),
    ("the new assembly arm", "Titan Arm"),                    # cluster D — Titan Arm
    ("the motion controller box", "Bedrock controller"),
    ("the new radio telescope", "Meridian Array"),            # cluster E — Meridian Array
    ("the pivotal study", "Vega Trial"),                      # cluster F — Vega Trial
    ("the investigational agent", "Compound VX-19"),
]

_PROBE = ProbeSet(
    synonym_pairs=_SYNONYM_PAIRS,
    unrelated_pairs=_UNRELATED_PAIRS,
    contradiction_pairs=_CONTRADICTION_PAIRS,
    compatible_pairs=_COMPATIBLE_PAIRS,
    seed_pairs=_SEED_PAIRS,
)


# ── the derived result ───────────────────────────────────────────────────────────────────────────────
@dataclass
class CalibratedThresholds:
    suggest_sim: float
    high_sim: float
    contradiction_max_distance: float
    separable: bool
    # The vector-node-seed ceiling (DISTANCE space). None when the seed probe yields no signal
    # (empty/unembeddable seed_pairs) → the key is OMITTED from to_dict → the caller falls back to
    # Settings.retrieval_seed_max_distance (byte-identical). The other three still derive independently.
    seed_max_distance: float | None = None

    def to_dict(self) -> dict:
        """A plain, JSONB-serializable dict (what gets stored on Brain.calibrated_thresholds)."""
        d = {
            "suggest_sim": self.suggest_sim,
            "high_sim": self.high_sim,
            "contradiction_max_distance": self.contradiction_max_distance,
            "separable": self.separable,
        }
        if self.seed_max_distance is not None:
            d["seed_max_distance"] = self.seed_max_distance
        return d


# ── math primitives (numpy-free) ─────────────────────────────────────────────────────────────────────
def _cosine_sim(a, b) -> float | None:
    """Cosine similarity in [-1, 1], or None for a degenerate input (empty / mismatched dims / zero
    vector) — so a degenerate pair is DROPPED from the sample rather than skewing the distribution."""
    if not a or not b or len(a) != len(b):
        return None
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if not na or not nb:
        return None
    return dot / (na * nb)


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _quantile(xs: list[float], q: float) -> float:
    """Linear-interpolated quantile (numpy-free). Assumes xs non-empty."""
    s = sorted(xs)
    if len(s) == 1:
        return s[0]
    pos = q * (len(s) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return s[lo]
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


_REJECT_MIN = 0.90   # the unrelated-rejection floor the suggest_sim step-down must hold


# ── the derivation ─────────────────────────────────────────────────────────────────────────────────
def calibrate_thresholds(embed_fn: Callable[[str], "list[float] | None"], *,
                         probe: ProbeSet | None = None) -> CalibratedThresholds | None:
    """Derive (suggest_sim, high_sim, contradiction_max_distance, separable) from the probe embedded
    through `embed_fn`. Distribution-based, so it adapts to each embedder's cosine scale.

    BEST-EFFORT: never raises. Returns None when the probe cannot be embedded into a usable distribution
    (empty probe, an embedder that raises / returns None, degenerate zero vectors) — the caller then
    falls back to global Settings (today's behavior). `probe` defaults to the baked-in `_PROBE`; a test
    injects controlled geometry."""
    probe = probe or _PROBE

    # Embed every DISTINCT probe string once (cache), swallowing per-string failures → None.
    cache: dict[str, "list[float] | None"] = {}

    def _emb(text: str):
        if text not in cache:
            try:
                cache[text] = embed_fn(text)
            except Exception:  # noqa: BLE001 — best-effort: a raising embedder degrades to None
                cache[text] = None
        return cache[text]

    def _sims(pairs) -> list[float]:
        out: list[float] = []
        for a, b in pairs:
            s = _cosine_sim(_emb(a), _emb(b))
            if s is not None:
                out.append(s)
        return out

    syn = _sims(probe.synonym_pairs)
    unrel = _sims(probe.unrelated_pairs)
    contra_sims = _sims(probe.contradiction_pairs)

    # Degenerate / no-signal → None (safe conservative fallback = Settings). Need signal in all three
    # bands the two conventions draw on: SYN + UNREL (similarity) and contradiction (distance).
    if not syn or not unrel or not contra_sims:
        return None

    contra_d = [1.0 - s for s in contra_sims]
    unrel_d = [1.0 - u for u in unrel]

    # --- suggest_sim: separate SYN (keep) from UNREL (reject), biased toward recall. Over candidate
    #     thresholds (sorted unique sims), pick the t maximizing recall(SYN>=t) + rejection(UNREL<t),
    #     tie-break toward higher recall; then step DOWN to the lowest t still holding rejection >= 0.90.
    def _recall(t: float) -> float:
        return sum(1 for s in syn if s >= t) / len(syn)

    def _rejection(t: float) -> float:
        return sum(1 for u in unrel if u < t) / len(unrel)

    candidates = sorted(set(syn) | set(unrel))
    best_t = candidates[0]
    best_score = -1.0
    best_recall = -1.0
    for t in candidates:
        rc = _recall(t)
        score = rc + _rejection(t)
        if score > best_score + 1e-12 or (abs(score - best_score) <= 1e-12 and rc > best_recall):
            best_score, best_recall, best_t = score, rc, t
    lowered = [t for t in candidates if t <= best_t and _rejection(t) >= _REJECT_MIN]
    suggest_sim = _clamp(min(lowered) if lowered else best_t, 0.02, 0.98)

    # --- high_sim: the auto-alias-safe band (belt-and-suspenders — the auto-alias path ALSO requires
    #     normalization-equivalence). SYN 90th-percentile, clamped to [suggest_sim, 0.99].
    high_sim = _clamp(_quantile(syn, 0.90), lo=suggest_sim, hi=0.99)

    # --- contradiction_max_distance: never skip a real contradiction. max(CONTRA_d) + a small margin
    #     (floored at 0.03; scaled to the gap up to the clearly-unrelated tail), clamped to [0.05, 1.95].
    maxc = max(contra_d)
    gap = min(unrel_d) - maxc
    margin = max(0.03, 0.10 * gap)
    contradiction_max_distance = _clamp(maxc + margin, 0.05, 1.95)

    # --- separable: is there a clean gap between the contradiction band and the clearly-unrelated tail?
    #     Drives the transparent "safe to enable the contradiction pre-filter" hint ONLY — never an auto-enable.
    separable = maxc < min(unrel_d)

    # --- seed_max_distance (vector node-seeding): the ceiling below which a node is "close enough" to a seed chunk to be
    #     vector-seeded. Mirrors the contradiction-ceiling derivation in DISTANCE space: cover EVERY
    #     genuine paraphrase->name pair (recall-oriented — never miss the synonym) then a small margin
    #     up toward the clearly-unrelated tail, clamped to a sane [0.15, 0.60]. Best-effort: if the seed
    #     probe has no usable signal, leave it None so the caller falls back to Settings — the other
    #     three thresholds above still derive (a missing seed signal does not fail calibration wholesale).
    seed_sims = _sims(probe.seed_pairs)
    seed_max_distance: float | None = None
    if seed_sims:
        seed_d = [1.0 - s for s in seed_sims]
        max_seed = max(seed_d)
        seed_margin = max(0.03, 0.10 * (min(unrel_d) - max_seed))
        raw_seed = max_seed + seed_margin
        # If the genuine paraphrase->name band spills past the SAFE upper clamp (0.60), this embedder
        # can't support vector-seeding without an unsafely-loose ceiling → return None so the caller
        # keeps the conservative Settings default. A correctness-adjacent knob: never loosen seeding into
        # noise for a marginal recall gain (the k-capped seed step would still admit noisy nearest nodes).
        # e.g. text-embedding-3-small's paraphrase->name band is 0.49-0.74 (median 0.64) → None; a
        # cleanly-capturable band (bge-small 0.22-0.47 → ~0.50) derives normally.
        seed_max_distance = None if raw_seed > 0.60 else round(_clamp(raw_seed, 0.15, 0.60), 4)

    return CalibratedThresholds(
        suggest_sim=round(suggest_sim, 4),
        high_sim=round(high_sim, 4),
        contradiction_max_distance=round(contradiction_max_distance, 4),
        separable=bool(separable),
        seed_max_distance=seed_max_distance,
    )


# ── the pre-baked per-model table ─────────────────────────────────────────────────────────────────────
# { bare embed_model_id -> {suggest_sim, high_sim, contradiction_max_distance, separable} }.
# resolve_calibration() strips the litellm "provider/" prefix (bedrock/openai/anthropic/ollama) before
# lookup, so a stored id like "bedrock/amazon.titan-embed-text-v2:0" hits the bare key here; the
# "local/" prefix is part of the key and is NOT stripped.
_CALIBRATION_TABLE: dict[str, dict] = {
    # Titan v2 — the shipped, evaluation-validated defaults. PINNED (do NOT let a probe regress the
    # validated Titan behavior). separable=False: on real Titan the genuine-contradiction band (~0.75)
    # OVERLAPS the clearly-unrelated tail (>0.80) — no clean gap — which is WHY it ships default-OFF.
    # seed_max_distance PINNED to the shipped 0.25 (Settings.retrieval_seed_max_distance): on Titan the
    # paraphrase->node band already sits <= 0.25, so the default is correct — do NOT let a probe regress it.
    "amazon.titan-embed-text-v2:0": {
        "suggest_sim": 0.18, "high_sim": 0.92, "contradiction_max_distance": 0.80,
        "seed_max_distance": 0.25, "separable": False,
    },
    # BAAI/bge-small-en-v1.5 (the bundled local fastembed embedder) — probe-derived + baked here
    # (see tests/test_calibration.py::test_probe_on_bge_small_reproduces_table_entry). Recomputed by
    # running the baked probe through the real local embedder; free/offline. Note the WILDLY different
    # scale from Titan: bge-small runs "hot" (synonyms 0.65–0.90, so Titan's 0.18 would over-suggest
    # everything) and its contradictions embed FAR closer (CONTRA distance 0.04–0.30, ceiling 0.33 vs
    # Titan's 0.80) — the exact per-embedder rescale this feature exists to handle automatically.
    # seed_max_distance is probe-derived on the REAL local embedder too (0.4956): on bge-small a
    # paraphrase lands 0.32–0.47 from its entity name (vs <=0.25 on Titan), so the shipped 0.25 default
    # is INERT here — synonym node-seeding silently degraded to substring-only. The calibrated ~0.50
    # ceiling is what makes synonym node-seeding fire on the free default embedder (see the reproduce-table-entry test).
    "local/bge-small-en-v1.5": {
        "suggest_sim": 0.6626, "high_sim": 0.8827,
        "contradiction_max_distance": 0.3289, "seed_max_distance": 0.4956, "separable": False,
    },
    # OpenAI text-embedding-3-small — probe-derived on the REAL embedder (2026-08-13, ~66 embeds, ≪$0.01).
    # Mid-contrast scale (synonyms 0.35–0.70, unrelated 0.32–0.78, contradictions dist 0.02–0.44): the
    # synonym/unrelated label bands OVERLAP (some negatives — Author/Editor, teaspoon/tablespoon — are
    # genuinely adjacent, and the probe embeds bare labels while vocab embeds "label: definition"), so the
    # recall-biased suggest_sim over-suggests somewhat (bounded — the suggestions are reversible + human-gated
    # + recurrence-floored, and this is no worse than the uncalibrated 0.18 default). separable=False: the
    # contradiction band overlaps the unrelated tail → it stays default-OFF; the 0.47 ceiling still clears
    # every probe contradiction (max 0.44) so the pre-filter is fail-safe IF enabled
    # (probe fidelity + a precision/held-out-eval improvement is a follow-up).
    # seed_max_distance PINNED to the safe 0.25 (Settings default), informed by the REAL probe
    # (2026-08-13, ≤$0.01): text-embedding-3-small's paraphrase->name band is 0.49-0.74 (median 0.64),
    # which SATURATES the safe 0.60 clamp — even 0.60 catches only ~3/12 concept bridges while risking
    # noisy k-capped seeds, so `calibrate_thresholds` returns None here and OpenAI keeps the conservative
    # default. Substring-seeding still works; vector-seeding is a genuine weak-spot on this embedder
    # (a descriptive paraphrase sits far from a proper name in its space) — prefer Titan/bge-small for
    # strong node-seeding. This pins that safe outcome explicitly (0.25 == Settings.retrieval_seed_max_distance).
    "text-embedding-3-small": {
        "suggest_sim": 0.3541, "high_sim": 0.6567, "contradiction_max_distance": 0.4689,
        "seed_max_distance": 0.25, "separable": False,
    },
}

# The litellm inference-provider prefixes stripped before a table lookup (local/ is intentionally kept).
_STRIPPABLE_PREFIXES = ("bedrock/", "openai/", "anthropic/", "ollama_chat/", "ollama/")


def _table_lookup(model_id: str) -> dict | None:
    if not model_id:
        return None
    if model_id in _CALIBRATION_TABLE:
        return _CALIBRATION_TABLE[model_id]
    for pfx in _STRIPPABLE_PREFIXES:
        if model_id.startswith(pfx):
            bare = model_id[len(pfx):]
            if bare in _CALIBRATION_TABLE:
                return _CALIBRATION_TABLE[bare]
            break
    return None


def resolve_calibration(model_id: str,
                        embed_fn: Callable[[str], "list[float] | None"],
                        *, allow_probe: bool = True) -> dict | None:
    """The calibration a brain pinned to `model_id` should store: the pre-baked table entry when known
    (instant, zero cost — `embed_fn` is NOT called), else the runtime probe via `embed_fn`.

    The TABLE lookup is always safe (a pure dict lookup, no embedder call), so it runs regardless of
    `allow_probe`. The PROBE fallback needs a REAL semantic embedder — a caller that can't guarantee one
    (e.g. import under the `fake` test provider, where a hash embedder would derive nonsense) passes
    `allow_probe=False` to skip it and fall back to Settings.

    BEST-EFFORT: returns None on ANY failure (unknown model + a degenerate/unreachable/disallowed probe)
    so the caller falls back to global Settings and brain creation / import never crashes or blocks."""
    entry = _table_lookup(model_id)
    if entry is not None:
        return dict(entry)
    if not allow_probe:
        return None
    try:
        ct = calibrate_thresholds(embed_fn)
    except Exception:  # noqa: BLE001 — defense in depth; calibrate_thresholds already swallows
        return None
    return ct.to_dict() if ct is not None else None


def calibration_for_new_brain(settings, embed_model_id: str,
                              embed_fn: Callable[[str], "list[float] | None"]) -> dict | None:
    """The calibration to stamp on a NEW brain at creation, gated + best-effort. Returns None (⇒ NULL ⇒
    global Settings fallback, byte-identical) for the `fake` test provider or an empty/unpinned embedder;
    otherwise delegates to `resolve_calibration` (table-first, probe-fallback). Never raises — a failure
    to calibrate must never block or crash brain creation."""
    if getattr(settings, "llm_provider", "") == "fake" or not embed_model_id:
        return None
    try:
        return resolve_calibration(embed_model_id, embed_fn)
    except Exception:  # noqa: BLE001 — best-effort: creation must never fail on calibration
        return None


# ── per-brain runtime override + Settings fallback ───────────────────────────────────────────────────
def _finite_float(v) -> float | None:
    """A finite float from an untrusted JSONB value, else None (→ Settings fallback). NEVER raises — a
    malformed `calibrated_thresholds` row (wrong type, non-numeric, NaN/±inf) must degrade to the trusted
    Settings default, not crash ingest (which reads these on every commit)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def resolve_brain_thresholds(brain, settings) -> tuple[float, float, float, float]:
    """(suggest_sim, high_sim, contradiction_max_distance, seed_max_distance) for a brain: the brain's
    calibrated override per key where present + well-formed, else the global Settings default (suggest_sim
    / contradiction_max_distance / seed_max_distance) or the vocab module constant (high_sim, which has no
    Settings mirror).

    Hardened against an untrusted/malformed `calibrated_thresholds` JSONB (non-dict, non-numeric, NaN/±inf):
    such a value degrades PER KEY to Settings — never crashes ingest (this is read on every commit), never
    yields a non-finite ceiling (a `-inf` would silently skip EVERY contradiction check; a huge/negative
    seed ceiling would widen/void the vector-node-seed step). Present values are clamped to the SAME safe ranges the
    derivation guarantees, so even a well-formed-but-out-of-range direct DB write can't disable a
    correctness check (e.g. a 0.0/negative ceiling can't skip every pair). NULL / brain=None / non-dict →
    all Settings, so existing brains + the default Titan user are byte-identical. Legitimate stored values
    are already in range, so clamping is a no-op for them."""
    from stoa.vocab import HIGH_SIM

    ct = getattr(brain, "calibrated_thresholds", None) if brain is not None else None
    if not isinstance(ct, dict):
        ct = {}
    suggest = _finite_float(ct.get("suggest_sim"))
    high = _finite_float(ct.get("high_sim"))
    contra = _finite_float(ct.get("contradiction_max_distance"))
    seed = _finite_float(ct.get("seed_max_distance"))
    suggest = _clamp(suggest, 0.02, 0.98) if suggest is not None else settings.vocab_merge_suggest_min_similarity
    contra = _clamp(contra, 0.05, 1.95) if contra is not None else settings.reconcile_contradiction_max_distance
    high = _clamp(high, suggest, 0.99) if high is not None else HIGH_SIM
    seed = _clamp(seed, 0.05, 1.95) if seed is not None else settings.retrieval_seed_max_distance
    return (suggest, high, contra, seed)
