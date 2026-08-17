"""Offline structural tests for the public-multi-hop-QA dataset adapter (stoa.eval.bench.datasets).

These are PURE tests: no network, no DB, no LLM. Each test seeds a temp ``cache_dir`` with a tiny
hand-authored raw fixture (so ``prepare_dataset`` finds a cached raw file and never downloads), then
asserts the produced open-retrieval corpus + queries.yaml + manifest are internally consistent:

  * correct #questions sampled + stratified counts,
  * every GOLD paragraph is a corpus doc AND its slug is in the question's ``relevant_source_ids``
    (gold-slug integrity — recall scoring depends on this identity),
  * distractor paragraphs land in the corpus but are NOT gold,
  * a paragraph shared by two questions is deduped to ONE doc,
  * ``answer`` / ``answer_aliases`` are populated,
  * query ids are prefixed ``mh-`` (so the bench report buckets them as multi_hop),
  * queries.yaml round-trips through ``load_eval_set``,
  * manifest counts are correct + deterministic (same seed -> identical sampled_ids + slugs).

One ``RUN_NET=1``-gated test really downloads n=3 from each source to prove the live path.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from stoa.eval.bench.datasets import Manifest, prepare_dataset
from stoa.eval.fixtures import load_eval_set
from stoa.eval.metrics import _normalize

_FIX = Path(__file__).parent / "fixtures" / "bench_datasets"

# name -> (committed fixture filename, the cache filename prepare_dataset looks for)
_CACHE_NAMES = {
    "musique": ("musique_dev_sample.jsonl", "musique_ans_v1.0_dev.jsonl"),
    "2wiki": ("2wiki_dev_sample.json", "2wiki_dev.json"),
    "hotpotqa": ("hotpotqa_dev_sample.jsonl", "hotpotqa_dev_distractor.jsonl"),
}

# a marker string carried by the paragraph deliberately SHARED between two fixture questions
_DEDUP_MARKER = {
    "musique": "Orion uses Aurora",
    "2wiki": "Paris is the capital of France",
    "hotpotqa": "Seattle is a city in Washington",
}

_EXPECTED_STRATA = {
    "musique": {"2hop": 2, "3hop": 1},
    "2wiki": {"comparison": 2, "compositional": 1},
    "hotpotqa": {"bridge": 2, "comparison": 1},
}


def _seed_cache(name: str, cache_dir: Path) -> None:
    fixture_name, cache_name = _CACHE_NAMES[name]
    shutil.copy(_FIX / fixture_name, cache_dir / cache_name)


def _prepare(name: str, base: Path, *, n: int = 3, seed: int = 7):
    base = Path(base)
    cache = base / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    _seed_cache(name, cache)
    corpus = base / "corpus"
    qpath = base / "queries.yaml"
    manifest = prepare_dataset(
        name,
        n=n,
        seed=seed,
        cache_dir=str(cache),
        out_corpus_dir=str(corpus),
        out_queries_path=str(qpath),
        seed_k=10,
    )
    return manifest, corpus, qpath


@pytest.mark.parametrize("name", ["musique", "2wiki", "hotpotqa"])
def test_prepare_common_invariants(name, tmp_path):
    manifest, corpus, qpath = _prepare(name, tmp_path)

    assert isinstance(manifest, Manifest)
    assert manifest.dataset == name
    assert manifest.seed == 7
    assert manifest.n_questions == 3
    assert manifest.n_corpus_docs == 8      # 9 candidate paras, one deduped
    assert manifest.n_gold_paras == 6       # 2 gold paras x 3 questions
    assert manifest.strata == _EXPECTED_STRATA[name]

    es = load_eval_set(str(qpath))          # raises on duplicate ids / invalid schema
    assert es.seed_k == 10
    assert len(es.queries) == 3

    corpus_files = {p.name for p in corpus.glob("*.md")}
    assert len(corpus_files) == 8

    for q in es.queries:
        assert q.id.startswith("mh-"), f"{q.id} not prefixed mh-"
        assert q.multi_hop is True
        assert q.must_cite is True
        assert q.no_answer_expected is False
        assert q.content_type == "wiki"
        assert q.answer, f"{q.id} has empty gold answer"
        assert q.relevant_source_ids
        # gold-slug integrity: every gold passage is a real corpus doc whose slug is in relevant_source_ids,
        # and its quote is a verbatim (whitespace-normalized) substring of that doc.
        for gp in q.gold_passages:
            assert gp.source in corpus_files, f"{q.id}: gold {gp.source} missing from corpus"
            assert gp.source in q.relevant_source_ids
            body = (corpus / gp.source).read_text()
            assert _normalize(gp.quote) in _normalize(body), (
                f"{q.id}: gold quote not verbatim in {gp.source}: {gp.quote!r}")
        for src in q.relevant_source_ids:
            assert src in corpus_files


@pytest.mark.parametrize("name", ["musique", "2wiki", "hotpotqa"])
def test_distractors_present_but_not_gold(name, tmp_path):
    _, corpus, qpath = _prepare(name, tmp_path)
    es = load_eval_set(str(qpath))
    gold_slugs = {gp.source for q in es.queries for gp in q.gold_passages}
    all_slugs = {p.name for p in corpus.glob("*.md")}
    distractors = all_slugs - gold_slugs
    # every fixture question carries a non-supporting distractor paragraph -> some docs are non-gold
    assert distractors, "expected distractor docs in the pooled corpus"
    # and none of the distractor docs is claimed as gold by any query
    for q in es.queries:
        assert not (set(q.relevant_source_ids) & distractors)


@pytest.mark.parametrize("name", ["musique", "2wiki", "hotpotqa"])
def test_shared_paragraph_deduped_to_one_doc(name, tmp_path):
    manifest, corpus, _ = _prepare(name, tmp_path)
    marker = _DEDUP_MARKER[name]
    hits = [p for p in corpus.glob("*.md") if marker in p.read_text()]
    assert len(hits) == 1, f"{name}: shared paragraph {marker!r} not deduped (found {len(hits)} docs)"
    assert manifest.n_corpus_docs == 8


def test_musique_answer_and_aliases(tmp_path):
    manifest, _, qpath = _prepare("musique", tmp_path)
    by_id = {q.id: q for q in load_eval_set(str(qpath)).queries}
    q1 = by_id["mh-musique-q_mu_1"]
    assert q1.answer == "Aurora"
    assert q1.answer_aliases == ["AuroraDB"]
    q3 = by_id["mh-musique-q_mu_3"]
    assert q3.answer == "Neptune"
    assert q3.answer_aliases == []
    # manifest keeps the ORIGINAL (unprefixed) ids
    assert set(manifest.sampled_ids) == {"q_mu_1", "q_mu_2", "q_mu_3"}


@pytest.mark.parametrize("name", ["2wiki", "hotpotqa"])
def test_nonmusique_aliases_empty(name, tmp_path):
    _, _, qpath = _prepare(name, tmp_path)
    for q in load_eval_set(str(qpath)).queries:
        assert q.answer
        assert q.answer_aliases == []


def test_manifest_written_to_disk(tmp_path):
    manifest, corpus, _ = _prepare("musique", tmp_path)
    mpath = corpus.parent / "musique_manifest.json"
    assert mpath.exists()
    data = json.loads(mpath.read_text())
    assert data["n_questions"] == 3
    assert data["dataset"] == "musique"
    assert data == manifest.to_dict()


@pytest.mark.parametrize("name", ["musique", "2wiki", "hotpotqa"])
def test_determinism_same_seed(name, tmp_path):
    m1, c1, _ = _prepare(name, tmp_path / "a")
    m2, c2, _ = _prepare(name, tmp_path / "b")
    assert m1.sampled_ids == m2.sampled_ids
    assert m1.to_dict() == m2.to_dict()
    assert {p.name for p in c1.glob("*.md")} == {p.name for p in c2.glob("*.md")}


def test_stratified_subsample_is_deterministic(tmp_path):
    # n < total exercises the proportional stratified sampler (not just "take all")
    m1, _, _ = _prepare("musique", tmp_path / "a", n=2, seed=11)
    m2, _, _ = _prepare("musique", tmp_path / "b", n=2, seed=11)
    assert m1.n_questions == 2
    assert m1.sampled_ids == m2.sampled_ids
    assert m1.strata == {"2hop": 1, "3hop": 1}


@pytest.mark.skipif(os.environ.get("RUN_NET") != "1", reason="requires network (RUN_NET=1)")
@pytest.mark.parametrize("name", ["musique", "2wiki", "hotpotqa"])
def test_live_download_smoke(name, tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    corpus = tmp_path / "corpus"
    qpath = tmp_path / "queries.yaml"
    manifest = prepare_dataset(
        name, n=3, seed=7, cache_dir=str(cache),
        out_corpus_dir=str(corpus), out_queries_path=str(qpath),
    )
    assert manifest.n_questions == 3
    es = load_eval_set(str(qpath))
    assert len(es.queries) == 3
    assert manifest.n_corpus_docs > 3
    for q in es.queries:
        assert q.id.startswith("mh-")
        assert q.answer
