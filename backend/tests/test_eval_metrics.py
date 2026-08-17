import math

from stoa.eval.metrics import recall_at_k, hit_rate_at_k, mrr


def test_recall_at_k_counts_relevant_in_top_k():
    # ranked best-first: a, b, c, d ; relevant = {a, d}
    assert recall_at_k(["a", "b", "c", "d"], {"a", "d"}, k=2) == 0.5   # only a in top-2
    assert recall_at_k(["a", "b", "c", "d"], {"a", "d"}, k=4) == 1.0   # both in top-4


def test_recall_at_k_dedupes_ranked_ids():
    # a source repeated in the ranked list counts once; dedupe happens BEFORE the top-k cut
    # (so the two distinct sources {a, b} both fall in the window). At runtime the trace feeds
    # an already-source-deduped list, so this is the faithful contract.
    assert recall_at_k(["a", "a", "b"], {"a", "b"}, k=2) == 1.0  # dedupe→[a,b], top-2={a,b}


def test_recall_at_k_no_relevant_returns_nan():
    # no-answer-expected queries have no gold; recall is undefined → NaN (runner skips it)
    assert math.isnan(recall_at_k(["a", "b"], set(), k=2))


def test_hit_rate_at_k_is_binary():
    assert hit_rate_at_k(["a", "b"], {"b"}, k=2) == 1.0
    assert hit_rate_at_k(["a", "b"], {"z"}, k=2) == 0.0


def test_mrr_uses_first_relevant_rank():
    assert mrr(["a", "b", "c"], {"b"}) == 0.5        # first relevant at rank 2 → 1/2
    assert mrr(["a", "b", "c"], {"a"}) == 1.0        # rank 1 → 1/1
    assert mrr(["a", "b", "c"], {"z"}) == 0.0        # none relevant → 0


from stoa.eval.metrics import ndcg_at_k, hit_at_n


def test_ndcg_at_k_perfect_order_is_one():
    # all relevant at the top → nDCG 1.0
    assert ndcg_at_k(["a", "b", "c"], {"a", "b"}, k=3) == 1.0


def test_ndcg_at_k_rewards_higher_ranks():
    # relevant item at rank 1 scores higher than at rank 3
    high = ndcg_at_k(["a", "x", "y"], {"a"}, k=3)
    low = ndcg_at_k(["x", "y", "a"], {"a"}, k=3)
    assert high > low
    # rank-1 single relevant against ideal (also rank 1) → 1.0
    assert high == 1.0
    # rank-3: DCG = 1/log2(4)=0.5 ; IDCG = 1/log2(2)=1.0 → 0.5
    assert math.isclose(low, 0.5)


def test_ndcg_at_k_no_relevant_is_nan():
    assert math.isnan(ndcg_at_k(["a", "b"], set(), k=2))


def test_hit_at_n_single_gold():
    # named-thing: does the one gold source land within top-n?
    assert hit_at_n(["s1", "s2", "s3"], "s1", n=1) == 1.0   # rank 1
    assert hit_at_n(["s2", "s1", "s3"], "s1", n=1) == 0.0   # rank 2, miss @1
    assert hit_at_n(["s2", "s1", "s3"], "s1", n=3) == 1.0   # within top-3


from stoa.eval.metrics import mcnemar


def test_mcnemar_counts_discordant_pairs():
    # A pass/fail vs B pass/fail over the SAME queries
    a = [True,  True,  False, False, True]
    b = [True,  False, True,  True,  True]
    res = mcnemar(a, b)
    # b_fixed = A-fail & B-pass = indices 2,3 → 2 ; b_broke = A-pass & B-fail = index 1 → 1
    assert res.b_fixed == 2
    assert res.b_broke == 1
    assert 0.0 <= res.p_value <= 1.0


def test_mcnemar_no_discordant_is_p1():
    res = mcnemar([True, False], [True, False])
    assert res.b_fixed == 0 and res.b_broke == 0
    assert res.p_value == 1.0


def test_mcnemar_strongly_one_sided_is_significant():
    # B fixes 9, breaks 0 → exact two-sided binomial p = 2 * 0.5^9 ≈ 0.0039
    a = [False] * 9 + [True]
    b = [True] * 9 + [True]
    res = mcnemar(a, b)
    assert res.b_fixed == 9 and res.b_broke == 0
    assert res.p_value < 0.05
    assert math.isclose(res.p_value, 2 * (0.5 ** 9))


def test_recall_at_k_handles_k_beyond_list_length():
    assert recall_at_k(["a", "b"], {"a", "b"}, k=10) == 1.0


def test_recall_at_k_empty_ranked_list_is_zero():
    assert recall_at_k([], {"a"}, k=3) == 0.0


def test_metrics_non_positive_k_returns_zero_when_gold_present():
    assert recall_at_k(["a", "b"], {"a"}, k=0) == 0.0
    assert recall_at_k(["a", "b"], {"a"}, k=-1) == 0.0      # no negative-slice footgun
    assert hit_rate_at_k(["a", "b"], {"a"}, k=0) == 0.0
    assert ndcg_at_k(["a", "b"], {"a"}, k=0) == 0.0
    assert hit_at_n(["a", "b"], "a", n=0) == 0.0


def test_non_positive_k_still_nan_when_no_gold():
    import math as _m
    assert _m.isnan(recall_at_k(["a"], set(), k=-1))   # empty-gold NaN wins over the k-guard
