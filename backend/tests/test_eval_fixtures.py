import pytest

from stoa.eval.fixtures import EvalQuery, EvalSet, load_eval_set


def test_load_eval_set_parses_minimal(tmp_path):
    p = tmp_path / "queries.yaml"
    p.write_text(
        "corpus_snapshot: '2026-06-27'\n"
        "seed_k: 8\n"
        "queries:\n"
        "  - id: q1\n"
        "    question: 'who works at Acme?'\n"
        "    content_type: email\n"
        "    relevant_source_ids: ['acme-intro.md']\n"
        "    expected_answer_points: ['Alice works at Acme']\n"
        "    must_cite: true\n"
    )
    es = load_eval_set(str(p))
    assert isinstance(es, EvalSet)
    assert es.seed_k == 8
    assert len(es.queries) == 1
    q = es.queries[0]
    assert q.id == "q1"
    assert q.relevant_source_ids == ["acme-intro.md"]
    # optional axes default sensibly
    assert q.named_thing is None
    assert q.graph_dependent is False
    assert q.no_answer_expected is False


def test_eval_query_optional_axes_parse():
    q = EvalQuery(id="q2", question="Robert?", content_type="narrative",
                  relevant_source_ids=["bob.md"], named_thing="alias",
                  graph_dependent=True)
    assert q.named_thing == "alias"
    assert q.graph_dependent is True


def test_no_answer_query_needs_no_gold():
    # a no_answer_expected query legitimately has empty relevant_source_ids
    q = EvalQuery(id="q3", question="unknowable?", content_type="email",
                  relevant_source_ids=[], no_answer_expected=True)
    assert q.no_answer_expected is True
    assert q.relevant_source_ids == []


def test_eval_query_bridge_submodel_parses():
    """The synonym-bridge gold block (canonical_name / synonym_phrase / establishing_doc /
    synonym_doc) parses into a GoldBridge — it must no longer be silently dropped by the loader."""
    from stoa.eval.fixtures import GoldBridge
    q = EvalQuery(id="q", question="?", content_type="narrative",
                  relevant_source_ids=["a.md", "b.md"],
                  bridge={"canonical_name": "Project Helios",
                          "synonym_phrase": "the flagship program",
                          "establishing_doc": "a.md", "synonym_doc": "b.md"})
    assert isinstance(q.bridge, GoldBridge)
    assert q.bridge.canonical_name == "Project Helios"
    assert q.bridge.synonym_phrase == "the flagship program"
    assert q.bridge.establishing_doc == "a.md"
    assert q.bridge.synonym_doc == "b.md"


def test_eval_query_bridge_defaults_none():
    """A query with no bridge block leaves q.bridge None (source-level-only queries unaffected)."""
    q = EvalQuery(id="q", question="?", content_type="narrative", relevant_source_ids=["a.md"])
    assert q.bridge is None


def test_load_eval_set_rejects_duplicate_ids(tmp_path):
    p = tmp_path / "dupe.yaml"
    p.write_text(
        "queries:\n"
        "  - id: q1\n    question: 'a'\n    content_type: email\n    relevant_source_ids: ['x']\n"
        "  - id: q1\n    question: 'b'\n    content_type: email\n    relevant_source_ids: ['y']\n"
    )
    with pytest.raises(ValueError, match="duplicate"):
        load_eval_set(str(p))
