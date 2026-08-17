import math
from stoa.eval.metrics import all_recall_at_k, passage_recall_at_k, all_passage_recall_at_k


def test_all_recall_requires_every_gold_in_topk():
    assert all_recall_at_k(["a", "b", "c"], {"a", "b"}, 3) == 1.0
    assert all_recall_at_k(["a", "x", "c"], {"a", "b"}, 3) == 0.0   # b missing → 0
    assert all_recall_at_k(["a", "b"], {"a", "b"}, 1) == 0.0        # only top-1 counts → b out


def test_all_recall_nan_on_no_gold():
    assert math.isnan(all_recall_at_k(["a"], set(), 3))


def test_passage_recall_substring_match_normalized():
    chunks = ["Intro.\n\nAurora stays the SYSTEM   of record for Orion. More text."]
    assert passage_recall_at_k(chunks, ["aurora stays the system of record"], 5) == 1.0
    assert passage_recall_at_k(chunks, ["Helsinki is the region"], 5) == 0.0


def test_passage_recall_fraction_and_k_window():
    chunks = ["chunk one has alpha", "chunk two has beta"]
    assert passage_recall_at_k(chunks, ["alpha", "beta"], 2) == 1.0
    assert passage_recall_at_k(chunks, ["alpha", "beta"], 1) == 0.5


def test_passage_recall_nan_on_no_gold():
    assert math.isnan(passage_recall_at_k(["x"], [], 5))


def test_all_passage_recall_all_or_nothing():
    chunks = ["has alpha", "has beta"]
    assert all_passage_recall_at_k(chunks, ["alpha", "beta"], 2) == 1.0
    assert all_passage_recall_at_k(chunks, ["alpha", "gamma"], 2) == 0.0
    assert math.isnan(all_passage_recall_at_k(chunks, [], 2))
