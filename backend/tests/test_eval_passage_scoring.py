import math
from stoa.eval.run import _passage_scores
from stoa.eval.fixtures import EvalQuery, GoldPassage
from stoa.retrieval.schemas import SeedChunk


def _q(**kw):
    base = dict(id="q", question="?", content_type="spec")
    base.update(kw)
    return EvalQuery(**base)


def test_passage_scores_single_hop_quote_found():
    q = _q(gold_passages=[GoldPassage(source="a.md", quote="Aurora is the system of record")])
    chunks = [SeedChunk(source_title="a.md", text="Intro. Aurora is the system of record. End.")]
    s = _passage_scores(q, chunks, k=5)
    assert s["passage_recall"] == 1.0
    assert s["all_passage_recall"] == 1.0


def test_passage_scores_multi_hop_requires_all():
    q = _q(multi_hop=True, gold_passages=[
        GoldPassage(source="a.md", quote="Aurora is the system of record"),
        GoldPassage(source="b.md", quote="Dana owns Orion")])
    chunks = [SeedChunk(source_title="a.md", text="Aurora is the system of record.")]  # b missing
    s = _passage_scores(q, chunks, k=5)
    assert s["passage_recall"] == 0.5
    assert s["all_passage_recall"] == 0.0


def test_passage_scores_nan_when_no_gold_passages():
    q = _q(relevant_source_ids=["a.md"])   # source-level only, no gold_passages
    s = _passage_scores(q, [SeedChunk(source_title="a.md", text="x")], k=5)
    assert math.isnan(s["passage_recall"])
    assert math.isnan(s["all_passage_recall"])
