"""Structural + honesty guarantees for the deterministic bench corpus generator.

These are PURE tests (no DB/LLM): they validate the generated docs + eval set are internally consistent,
that gold labels are verbatim (so passage-recall can match), and that each bucket is built the way the
spec requires (multi-hop crosses docs, alias defeats lexical overlap, temporal comes in pairs, etc.).
"""
from __future__ import annotations

from stoa.eval.bench.corpus_gen import generate, write_corpus
from stoa.eval.fixtures import load_eval_set
from stoa.eval.metrics import _normalize

# Known non-canonical surface forms used in alias questions (must NOT appear in the answer-bearing gold).
_ALIASES = ["R. Chen", "Bob", "D. Okafor", "P. Raman"]


def _bucket(qid: str) -> str:
    return qid.split("-", 1)[0]


def test_generate_is_deterministic():
    a_docs, a_set = generate(size="medium", seed=7)
    b_docs, b_set = generate(size="medium", seed=7)
    assert a_docs == b_docs
    assert a_set.model_dump() == b_set.model_dump()


def test_gold_quotes_are_verbatim_substrings():
    docs, eval_set = generate(size="small", seed=7)
    norm_docs = {name: _normalize(body) for name, body in docs.items()}
    for q in eval_set.queries:
        for gp in q.gold_passages:
            assert gp.source in docs, f"{q.id}: gold source {gp.source} not in corpus"
            assert _normalize(gp.quote) in norm_docs[gp.source], (
                f"{q.id}: gold quote not a verbatim substring of {gp.source}: {gp.quote!r}")


def test_no_duplicate_ids_and_yaml_loads(tmp_path):
    out_dir = tmp_path / "bench_corpus"
    qpath = tmp_path / "queries_bench.yaml"
    write_corpus(str(out_dir), str(qpath), size="small", seed=7)
    loaded = load_eval_set(str(qpath))  # raises on duplicate ids
    ids = [q.id for q in loaded.queries]
    assert len(ids) == len(set(ids))
    assert len(loaded.queries) >= 30
    # the provenance note is present and underscore-prefixed (skipped by ingest)
    assert (out_dir / "_DESIGN.md").exists()
    # every generated corpus doc is a plain .md with no YAML frontmatter
    for md in out_dir.glob("*.md"):
        assert not md.read_text().startswith("---")


def test_bucket_counts_meet_minimums():
    _, eval_set = generate(size="medium", seed=7)
    counts: dict[str, int] = {}
    for q in eval_set.queries:
        counts[_bucket(q.id)] = counts.get(_bucket(q.id), 0) + 1
    assert counts.get("mh", 0) >= 10
    assert counts.get("alias", 0) >= 5
    assert counts.get("temp", 0) >= 6
    assert counts.get("hn", 0) >= 5
    assert counts.get("noans", 0) >= 4
    assert counts.get("ctrl", 0) >= 4


def test_multihop_has_two_distinct_gold_sources():
    _, eval_set = generate(size="small", seed=7)
    mh = [q for q in eval_set.queries if _bucket(q.id) == "mh"]
    assert mh
    for q in mh:
        assert q.multi_hop is True
        sources = {gp.source for gp in q.gold_passages}
        assert len(sources) >= 2, f"{q.id}: multi-hop needs >=2 distinct gold docs, got {sources}"


def test_alias_surface_form_absent_from_gold_quotes():
    docs, eval_set = generate(size="small", seed=7)
    alias_qs = [q for q in eval_set.queries if _bucket(q.id) == "alias"]
    assert alias_qs
    for q in alias_qs:
        nq = _normalize(q.question)
        assert any(_normalize(a) in nq for a in _ALIASES), f"{q.id}: no alias surface form in question"
        for gp in q.gold_passages:
            nquote = _normalize(gp.quote)
            for a in _ALIASES:
                assert _normalize(a) not in nquote, (
                    f"{q.id}: alias surface {a!r} leaked into gold quote {gp.quote!r}")
    # the confusable decoy person exists somewhere in the corpus
    assert any("bobby tran" in _normalize(body) for body in docs.values())


def test_temporal_has_current_and_asof_pairs():
    _, eval_set = generate(size="small", seed=7)
    temp = [q for q in eval_set.queries if _bucket(q.id) == "temp"]
    assert all(q.temporal for q in temp)
    # an entity (Orion) has both a current answer (Aurora) and an as-of answer (DynamoDB)
    answers = {q.id: " ".join(q.expected_answer_points) for q in temp}
    assert any("Aurora" in a for a in answers.values())
    assert any("DynamoDB" in a for a in answers.values())
    # and both an on-call "now" and an as-of on-call question exist
    assert any("now" in q.question.lower() for q in temp)
    assert any("q1 2025" in q.question.lower() for q in temp)


def test_hard_negative_has_near_distractors():
    docs, eval_set = generate(size="medium", seed=7)
    hn = [q for q in eval_set.queries if _bucket(q.id) == "hn"]
    assert hn
    for q in hn:
        if not q.id.endswith("datastore"):
            continue
        gold = {gp.source for gp in q.gold_passages}
        near = [name for name, body in docs.items()
                if name not in gold and "datastore" in _normalize(body)]
        assert len(near) >= 3, f"{q.id}: expected >=3 non-gold datastore docs, got {len(near)}"


def test_unanswerable_and_control_shape():
    _, eval_set = generate(size="small", seed=7)
    for q in eval_set.queries:
        if _bucket(q.id) == "noans":
            assert q.no_answer_expected is True
            assert q.relevant_source_ids == []
            assert q.must_cite is False
        if _bucket(q.id) == "ctrl":
            assert len({gp.source for gp in q.gold_passages}) == 1
            assert q.multi_hop is False


def test_distractor_ratio_scales_with_size():
    small_docs, _ = generate(size="small", seed=7)
    medium_docs, _ = generate(size="medium", seed=7)
    large_docs, _ = generate(size="large", seed=7)
    assert len(small_docs) < len(medium_docs) < len(large_docs)
    # medium should be distractor-heavy (headroom): >> the ~11 gold docs
    assert len(medium_docs) >= 90
