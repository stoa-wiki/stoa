import textwrap
from stoa.eval.fixtures import EvalQuery, GoldPassage, load_eval_set


def test_eval_query_accepts_gold_passages_and_multi_hop():
    q = EvalQuery(
        id="q1", question="x?", content_type="spec",
        gold_passages=[GoldPassage(source="a.md", quote="Aurora is the system of record."),
                       GoldPassage(source="b.md", quote="Dana owns Orion.", section="Owners")],
        multi_hop=True,
    )
    assert len(q.gold_passages) == 2
    assert q.gold_passages[0].source == "a.md"
    assert q.gold_passages[0].quote == "Aurora is the system of record."
    assert q.gold_passages[1].section == "Owners"
    assert q.multi_hop is True


def test_eval_query_backward_compatible_without_new_fields():
    q = EvalQuery(id="q2", question="y?", content_type="email",
                  relevant_source_ids=["c.md"])
    assert q.gold_passages == []
    assert q.multi_hop is False


def test_load_eval_set_parses_gold_passages(tmp_path):
    p = tmp_path / "q.yaml"
    p.write_text(textwrap.dedent("""
        seed_k: 8
        queries:
          - id: q1
            question: "What datastore does the project Dana owns use?"
            content_type: spec
            multi_hop: true
            relevant_source_ids: ["orion-spec.md", "orion-standup.md"]
            gold_passages:
              - source: orion-spec.md
                quote: "Aurora stays the system of record for Orion."
              - source: orion-standup.md
                quote: "Dana owns Orion."
            expected_answer_points: ["Aurora"]
    """))
    es = load_eval_set(str(p))
    assert es.queries[0].multi_hop is True
    assert len(es.queries[0].gold_passages) == 2
    assert es.queries[0].gold_passages[0].source == "orion-spec.md"
