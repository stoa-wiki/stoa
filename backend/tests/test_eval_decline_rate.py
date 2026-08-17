import math

from stoa.eval.run import RunReport, QueryRow


def _rep(rows):
    rep = RunReport()
    for r in rows:
        rep.rows.append(r)
    return rep


def test_decline_rate_averages_only_no_answer_rows():
    # Two null queries: one declined (1.0), one confabulated (0.0) → decline_rate 0.5.
    a = QueryRow(query_id="null-1", content_type="spec"); a.declined_correctly = 1.0
    b = QueryRow(query_id="null-2", content_type="spec"); b.declined_correctly = 0.0
    normal = QueryRow(query_id="q1", content_type="spec")   # declined_correctly stays NaN
    rep = _rep([a, b, normal])
    assert rep.aggregate()["decline_rate"] == 0.5


def test_decline_rate_nan_when_no_null_queries():
    normal = QueryRow(query_id="q1", content_type="spec")   # NaN
    rep = _rep([normal])
    assert math.isnan(rep.aggregate()["decline_rate"])
