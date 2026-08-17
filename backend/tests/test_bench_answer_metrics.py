"""Unit tests for the standard SQuAD/HotpotQA answer scorers (stoa.eval.bench.answer_metrics).

Pure Python — no DB, no LLM, no network, no randomness. These are the whole-answer EM/F1
and set-based Support-F1 metrics the public multi-hop QA benchmarks (SQuAD / HotpotQA /
2Wiki / MuSiQue) report, so the expected values here are the canonical-reference values,
asserted exactly (not merely ``> 0``).
"""
import math

from stoa.eval.bench.answer_metrics import (
    _tokens,
    answer_scores,
    exact_match,
    normalize_answer,
    support_f1,
    token_f1,
)


# ---------------------------------------------------------------------------
# 1) normalize_answer — the canonical SQuAD normalization
# ---------------------------------------------------------------------------

def test_normalize_lowercases():
    assert normalize_answer("PARIS") == "paris"


def test_normalize_removes_leading_article_and_fixes_whitespace():
    # "The White House" == "white house": the article is dropped and the space the
    # removal leaves behind is collapsed. This ONLY holds because white-space-fix runs
    # AFTER article removal (the canonical order) — a reversed order leaves a leading space.
    assert normalize_answer("The White House") == "white house"


def test_normalize_removes_all_three_articles_as_whole_words():
    assert normalize_answer("a cat an owl the dog") == "cat owl dog"


def test_normalize_does_not_strip_articles_inside_words():
    # whole-word only (\b...\b): "theater"/"another" keep their letters.
    assert normalize_answer("Theater") == "theater"
    assert normalize_answer("another") == "another"


def test_normalize_removes_ascii_punctuation():
    assert normalize_answer("Hello, World!") == "hello world"


def test_normalize_collapses_internal_and_edge_whitespace():
    assert normalize_answer("  Water   boils  ") == "water boils"


def test_normalize_strips_ascii_punctuation_in_numbers():
    # "$1,000.00" -> digits only (all of $ , . are ASCII string.punctuation).
    assert normalize_answer("$1,000.00") == "100000"


def test_normalize_only_strips_ascii_punctuation_not_unicode():
    # The canonical reference removes exactly set(string.punctuation) (ASCII). A straight
    # apostrophe is stripped; a Unicode curly apostrophe (U+2019) and em dash (U+2014) are NOT.
    assert normalize_answer("don't") == "dont"
    assert normalize_answer("don’t") == "don’t"
    assert normalize_answer("a—b") == "—b"  # article "a" gone; em dash kept


def test_normalize_all_articles_collapses_to_empty():
    assert normalize_answer("the a an") == ""


def test_tokens_is_normalized_split():
    assert _tokens("The White House") == ["white", "house"]
    assert _tokens("the a an") == []


# ---------------------------------------------------------------------------
# 2) exact_match — normalized whole-answer equality, MAX/ANY over golds
# ---------------------------------------------------------------------------

def test_exact_match_after_normalization():
    assert exact_match("The White House", ["white house"]) == 1.0


def test_exact_match_alias_hit_over_golds():
    # matches the second gold ("NYC") after normalization even though gold[0] differs.
    assert exact_match("nyc", ["New York City", "NYC"]) == 1.0


def test_exact_match_no_gold_matches_is_zero():
    assert exact_match("Paris", ["London", "Berlin"]) == 0.0


def test_exact_match_empty_golds_is_zero():
    assert exact_match("anything", []) == 0.0


def test_exact_match_number_punctuation_normalizes():
    assert exact_match("$1,000", ["1000"]) == 1.0


# ---------------------------------------------------------------------------
# 3) token_f1 — SQuAD token-level F1, MAX over golds
# ---------------------------------------------------------------------------

def test_token_f1_identical_is_one():
    assert token_f1("the cat sat", ["cat sat"]) == 1.0


def test_token_f1_partial_overlap_exact_fraction():
    # pred "the cat sat" -> tokens ["cat","sat"]; gold "cat sat here" -> ["cat","sat","here"].
    # common = 2. precision = 2/2 = 1.0, recall = 2/3, f1 = 2*p*r/(p+r) = 0.8.
    assert math.isclose(token_f1("the cat sat", ["cat sat here"]), 0.8)


def test_token_f1_no_overlap_is_zero():
    assert token_f1("cats", ["dogs"]) == 0.0


def test_token_f1_takes_max_over_golds():
    # gold[0] partial (0.8), gold[1] exact (1.0) -> max is 1.0.
    assert token_f1("the cat sat", ["cat sat here", "cat sat"]) == 1.0


def test_token_f1_empty_golds_is_zero():
    assert token_f1("anything", []) == 0.0


def test_token_f1_both_empty_is_one():
    # SQuAD v2 no-answer convention: empty-vs-empty agree -> F1 = 1.0.
    assert token_f1("", [""]) == 1.0
    assert token_f1("the a an", [""]) == 1.0  # pred normalizes to empty too


def test_token_f1_one_empty_is_zero():
    assert token_f1("something", [""]) == 0.0
    assert token_f1("", ["something"]) == 0.0


def test_token_f1_multiset_multiplicity():
    # "cat cat" vs "cat": common counts min multiplicity = 1.
    # precision = 1/2, recall = 1/1, f1 = 2*(0.5)*(1)/(1.5) = 2/3.
    assert math.isclose(token_f1("cat cat", ["cat"]), 2 / 3)


def test_token_f1_hotpot_yesno_special_answer_guard():
    # HotpotQA edge: a yes/no/noanswer GOLD vs a differing prediction -> 0 (no token credit).
    assert token_f1("no", ["yes"]) == 0.0
    assert token_f1("the answer is yes", ["yes"]) == 0.0
    # a yes/no/noanswer PREDICTION vs a differing gold -> 0.
    assert token_f1("yes", ["absolutely correct"]) == 0.0
    # exact special-answer agreement still scores 1.0.
    assert token_f1("Yes.", ["yes"]) == 1.0


# ---------------------------------------------------------------------------
# 4) answer_scores — convenience {em, f1} over gold + aliases
# ---------------------------------------------------------------------------

def test_answer_scores_exact():
    assert answer_scores("The White House", "white house") == {"em": 1.0, "f1": 1.0}


def test_answer_scores_partial_f1_without_em():
    # pred "cat sat here" vs gold "the cat sat": not equal (em 0), token overlap gives f1 0.8.
    s = answer_scores("cat sat here", "the cat sat")
    assert s["em"] == 0.0
    assert math.isclose(s["f1"], 0.8)


def test_answer_scores_alias_hit():
    s = answer_scores("nyc", "New York City", aliases=["NYC", "the Big Apple"])
    assert s == {"em": 1.0, "f1": 1.0}


def test_answer_scores_none_aliases_is_gold_only():
    s = answer_scores("Paris", "London", aliases=None)
    assert s == {"em": 0.0, "f1": 0.0}


# ---------------------------------------------------------------------------
# 5) support_f1 — set-based P/R/F1 over supporting-source identifiers
# ---------------------------------------------------------------------------

def test_support_f1_perfect():
    assert support_f1(["d1", "d2"], ["d1", "d2"]) == {
        "precision": 1.0,
        "recall": 1.0,
        "f1": 1.0,
    }


def test_support_f1_partial_symmetric_exact_values():
    # pred {d1,d2,d3}; gold {d1,d2,d4}; tp = 2.
    # precision = 2/3, recall = 2/3, f1 = 2/3.
    s = support_f1(["d1", "d2", "d3"], ["d1", "d2", "d4"])
    assert math.isclose(s["precision"], 2 / 3)
    assert math.isclose(s["recall"], 2 / 3)
    assert math.isclose(s["f1"], 2 / 3)


def test_support_f1_partial_asymmetric_exact_values():
    # pred {d1,d2}; gold {d1,d2,d3,d4}; tp = 2.
    # precision = 2/2 = 1.0, recall = 2/4 = 0.5, f1 = 2*1*0.5/1.5 = 2/3.
    s = support_f1(["d1", "d2"], ["d1", "d2", "d3", "d4"])
    assert math.isclose(s["precision"], 1.0)
    assert math.isclose(s["recall"], 0.5)
    assert math.isclose(s["f1"], 2 / 3)


def test_support_f1_dedupes_and_order_insensitive():
    s = support_f1(["d2", "d1", "d1"], ["d1", "d2"])
    assert s == {"precision": 1.0, "recall": 1.0, "f1": 1.0}


def test_support_f1_both_empty_is_one():
    assert support_f1([], []) == {"precision": 1.0, "recall": 1.0, "f1": 1.0}


def test_support_f1_one_empty_is_zero():
    assert support_f1(["d1"], []) == {"precision": 0.0, "recall": 0.0, "f1": 0.0}
    assert support_f1([], ["d1"]) == {"precision": 0.0, "recall": 0.0, "f1": 0.0}


def test_support_f1_no_overlap_is_zero():
    s = support_f1(["a", "b"], ["c", "d"])
    assert s == {"precision": 0.0, "recall": 0.0, "f1": 0.0}
