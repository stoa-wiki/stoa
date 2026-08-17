from stoa.eval.run import RunReport, QueryRow


def _rep(rows):
    rep = RunReport()
    for r in rows:
        rep.rows.append(r)
        if r.multi_hop:
            rep.by_multi_hop.setdefault("multi_hop", []).append(r)
    return rep


def test_multi_hop_slice_aggregate_isolates_hard_queries():
    # Two multi-hop (context_recall 1.0 and 0.0 → slice mean 0.5) + one easy single-hop (1.0).
    mh1 = QueryRow(query_id="mh-1", content_type="spec", context_recall=1.0); mh1.multi_hop = True
    mh2 = QueryRow(query_id="mh-2", content_type="spec", context_recall=0.0); mh2.multi_hop = True
    sh = QueryRow(query_id="sh-1", content_type="spec", context_recall=1.0)   # multi_hop False
    rep = _rep([mh1, mh2, sh])
    slice_rows = rep.by_multi_hop["multi_hop"]
    sub = RunReport(rows=list(slice_rows))
    assert sub.aggregate()["context_recall@k"] == 0.5      # NOT diluted by the easy single-hop
    # overall aggregate is higher (diluted) — proves the slice is the honest multi-hop number
    assert rep.aggregate()["context_recall@k"] > 0.5
