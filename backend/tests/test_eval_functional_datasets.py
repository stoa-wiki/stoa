"""Mechanical integrity tests for the functional-gate synthetic datasets (mirror the substring-verifier
pattern of tests/test_eval_corpus_multihop.py). These verify the GOLD is well-formed + self-consistent
BY CONSTRUCTION — independent of the feature implementations (no impl-circularity). The gate itself then
drives the real feature code against this gold."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml

EVAL = Path(__file__).resolve().parent.parent / "eval"


def _load(name):
    with open(EVAL / name) as fh:
        return yaml.safe_load(fh)


def _norm(s: str) -> str:
    """A generic whitespace/case fold (NOT the faithfulness impl) — an independent oracle for the
    'present under normalization' checks below."""
    return " ".join((s or "").split()).lower()


# ── F: vocab_gold.yaml ──────────────────────────────────────────────────────────────────────────────
def test_vocab_gold_has_at_least_four_domains_and_150ish_labels():
    g = _load("vocab_gold.yaml")
    assert len(g["domains"]) >= 4
    raw = (sum(len(grp["members"]) for grp in g["entity_twin_groups"])
           + sum(len(grp["members"]) for grp in g["relation_twin_groups"])
           + 2 * len(g["entity_distinct_pairs"]) + 2 * len(g["relation_distinct_pairs"])
           + len(g["labels"]))
    assert raw >= 120, f"want ~120-150 raw labels, got {raw}"


def test_vocab_gold_twin_groups_are_wellformed_and_cover_every_domain():
    g = _load("vocab_gold.yaml")
    covered = set()
    for grp in g["entity_twin_groups"] + g["relation_twin_groups"]:
        assert len(grp["members"]) >= 2, f"{grp['family']}: a twin group needs >=2 members"
        assert len(set(grp["members"])) == len(grp["members"]), f"{grp['family']}: duplicate members"
        covered.add(grp["domain"])
    for d in g["domains"]:
        assert d in covered, f"domain {d} has no twin group"


def test_vocab_gold_distinct_pairs_are_distinct_and_cover_the_spec_cases():
    g = _load("vocab_gold.yaml")
    for pair in g["entity_distinct_pairs"] + g["relation_distinct_pairs"]:
        assert pair["a"] != pair["b"], f"a distinct pair must have two different labels: {pair}"
    ent = {(p["a"], p["b"]) for p in g["entity_distinct_pairs"]}
    assert ("Author", "Editor") in ent, "spec-required Author != Editor missing"
    assert ("individual", "person") in ent, "spec-required individual !⊃ person missing"


def test_vocab_gold_relation_distinct_pairs_are_direction_flips():
    g = _load("vocab_gold.yaml")
    assert any((p["a"], p["b"]) == ("employed_by", "employs") for p in g["relation_distinct_pairs"])
    domains = {p["domain"] for p in g["relation_distinct_pairs"]}
    assert {"personal", "legal", "code"} <= domains


def test_vocab_gold_semantic_synonyms_target_seeds_and_are_not_normalization_twins():
    """The F merge-suggestion-recall RUN_EVAL gold: every pair targets a real SEED entity type and its
    raw label is NOT a normalization twin of that seed (else it would deterministically fold at step 1 —
    the point is to exercise the real-embedding SEMANTIC band). Constructed independently of the impl."""
    from stoa.vocab import normalize
    g = _load("vocab_gold.yaml")
    seeds = set(g["seed_entity_types"])
    pairs = g["semantic_synonym_pairs"]
    assert len(pairs) >= 10, f"need a real synonym-recall set, got {len(pairs)}"
    for p in pairs:
        assert p["onto_seed"] in seeds, f"{p['raw']}: onto_seed {p['onto_seed']} is not a seed type"
        assert normalize(p["raw"]) != normalize(p["onto_seed"]), \
            f"{p['raw']} is a normalization twin of {p['onto_seed']} — not a semantic-band test"


# ── G2: contradiction_pairs.yaml ──────────────────────────────────────────────────────────────────
def test_contradiction_pairs_wellformed_and_count():
    g = _load("contradiction_pairs.yaml")
    pairs = g["pairs"]
    assert 25 <= len(pairs) <= 40, f"want ~30 pairs, got {len(pairs)}"
    for p in pairs:
        assert isinstance(p["is_contradiction"], bool)
        assert 0.0 <= p["distance"] <= 2.0
        assert p["entity"] and p["existing"] and p["new"]


def test_contradiction_gold_contradictions_are_within_the_prefilter_envelope():
    # THE construct-verify invariant for contradictions_lost == 0: every genuine contradiction sits at
    # distance <= max_distance, so the prefilter (which skips only distance > max_distance) cannot drop it.
    g = _load("contradiction_pairs.yaml")
    md = g["max_distance"]
    for p in g["pairs"]:
        if p["is_contradiction"]:
            assert p["distance"] <= md, f"contradiction {p['entity']!r} at {p['distance']} > envelope {md}"
    # a boundary straddler AT the ceiling exists (a >= off-by-one regression would be caught).
    assert any(p["is_contradiction"] and p["distance"] == md for p in g["pairs"])
    # far consistent pairs exist (so the prefilter can actually save calls) + close consistent pairs.
    assert any((not p["is_contradiction"]) and p["distance"] > md for p in g["pairs"])
    assert any((not p["is_contradiction"]) and p["distance"] <= md for p in g["pairs"])


# ── C: valid_time_gold.yaml ─────────────────────────────────────────────────────────────────────────
def test_valid_time_gold_covers_5_types_and_3_domains():
    g = _load("valid_time_gold.yaml")
    rows = g["decisions"] + g["degrade"]
    assert len({r["type"] for r in rows}) >= 5, "need >=5 fact types (overfit guard)"
    assert len({r["domain"] for r in rows}) >= 3, "need >=3 domains"
    assert len(g["decisions"]) >= 15


def test_valid_time_decision_labels_are_valid():
    g = _load("valid_time_gold.yaml")
    for r in g["decisions"]:
        assert r["gold"] in ("coexist", "supersede"), f"{r['id']}: bad gold {r['gold']}"
        assert isinstance(r["new"], dict) and isinstance(r["existing"], dict)


def test_valid_time_degrade_rows_have_an_undated_side():
    g = _load("valid_time_gold.yaml")
    for r in g["degrade"]:
        assert r["new"].get("from") is None or r["existing"].get("from") is None, \
            f"{r['id']}: a degrade row must have an undated (no-from) side"


def test_valid_time_has_relative_and_explicit_subsets():
    g = _load("valid_time_gold.yaml")
    assert len(g["relative_strings"]) >= 8, "need a real fabrication-guard subset"
    for r in g["explicit_dates"]:
        assert r["precision"] in ("year", "month", "day", "datetime")


# ── A: provenance_gold ────────────────────────────────────────────────────────────────────────────
def test_provenance_docs_exist():
    m = _load("provenance_gold/manifest.yaml")
    for d in m["docs"]:
        assert (EVAL / "provenance_gold" / d).is_file(), f"missing doc {d}"


def test_provenance_quotes_are_verbatim_and_unique():
    """Provenance quotes MUST be a verbatim substring of their doc AND occur exactly once (an
    unambiguous gold offset). Mirrors the multihop verbatim-substring verifier."""
    m = _load("provenance_gold/manifest.yaml")
    text = {d: (EVAL / "provenance_gold" / d).read_text() for d in m["docs"]}
    n = 0
    for c in m["cases"]:
        if c["kind"] == "provenance":
            n += 1
            doc = text[c["doc"]]
            assert doc.count(c["quote"]) == 1, f"{c['doc']}: quote not verbatim-unique: {c['quote']!r}"
    assert n >= 10, f"provenance set underused ({n})"


def test_provenance_honest_fuzzy_are_present_only_under_normalization():
    m = _load("provenance_gold/manifest.yaml")
    text = {d: (EVAL / "provenance_gold" / d).read_text() for d in m["docs"]}
    n = 0
    for c in m["cases"]:
        if c["kind"] == "honest_fuzzy":
            n += 1
            doc = text[c["doc"]]
            assert c["quote"] not in doc, f"{c['doc']}: honest_fuzzy is exact, not a variant: {c['quote']!r}"
            assert _norm(c["quote"]) in _norm(doc), f"{c['doc']}: honest_fuzzy not present normalized"
    assert n >= 3


def test_provenance_fabrications_are_truly_absent():
    """Fabrications MUST be absent both verbatim AND under normalization (2nd oracle) — so a correct
    locator flags them."""
    m = _load("provenance_gold/manifest.yaml")
    text = {d: (EVAL / "provenance_gold" / d).read_text() for d in m["docs"]}
    n = 0
    for c in m["cases"]:
        if c["kind"] == "fabrication":
            n += 1
            doc = text[c["doc"]]
            assert c["quote"] not in doc, f"{c['doc']}: fabrication is present verbatim: {c['quote']!r}"
            assert _norm(c["quote"]) not in _norm(doc), \
                f"{c['doc']}: fabrication present under normalization: {c['quote']!r}"
    assert n >= 10, f"fabrication set underused ({n})"


# ── B1: event_tamper_fixture.py ─────────────────────────────────────────────────────────────────────
def _fixture():
    spec = importlib.util.spec_from_file_location("_evt_fixture", str(EVAL / "event_tamper_fixture.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_event_tamper_fixture_wellformed():
    fx = _fixture()
    assert fx.CHAIN_LENGTH >= 20
    names = {op["name"] for op in fx.AT_REST_TAMPERS}
    assert {"edit-summary", "middle-delete-gap", "reorder-seq"} <= names
    for op in fx.AT_REST_TAMPERS:
        assert callable(op["apply"]) and op["expect_reasons"]
    dup = fx.duplicate_seq_records()
    assert len(dup) == 2 and dup[0]["seq"] == dup[1]["seq"], "dup-seq fixture must duplicate a seq"
    assert callable(fx.doctor_bundle_records) and callable(fx.insert_legacy_rows)
