from pathlib import Path
from stoa.eval.external import load_external_dataset

SAMPLES = str(Path(__file__).resolve().parent.parent / "eval" / "external_samples")


def test_multihop_rag_maps_to_evalset_with_null_class():
    es = load_external_dataset("multihop_rag", data_dir=SAMPLES, sample=True)
    assert es is not None and len(es.queries) == 2
    inf = next(q for q in es.queries if "Dana" in q.question)
    assert inf.multi_hop is True
    assert sorted(g.source for g in inf.gold_passages) == ["orion-spec.md", "orion-standup.md"]
    nul = next(q for q in es.queries if "Nimbus" in q.question)
    assert nul.no_answer_expected is True
    assert nul.gold_passages == []


def test_musique_and_2wiki_load():
    assert load_external_dataset("musique", data_dir=SAMPLES, sample=True) is not None
    assert load_external_dataset("2wiki", data_dir=SAMPLES, sample=True) is not None


def test_missing_data_returns_none_not_crash(tmp_path):
    assert load_external_dataset("musique", data_dir=str(tmp_path), sample=False) is None


def test_unknown_dataset_returns_none():
    assert load_external_dataset("not_a_dataset", data_dir=SAMPLES, sample=True) is None
