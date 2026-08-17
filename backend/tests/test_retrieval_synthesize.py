from stoa.retrieval.synthesize import build_answer_prompt
from stoa.retrieval.schemas import ContextBlock, Citation


def _ctx():
    return ContextBlock(text="[1] Alice joined Acme in 2020 (notes.txt)",
                        citations=[Citation(n=1, source_title="notes.txt", ref="chunk:c1")])


def test_prompt_includes_question_and_context_and_citation_instruction():
    p = build_answer_prompt("When did Alice join?", _ctx())
    assert "When did Alice join?" in p
    assert "Alice joined Acme in 2020" in p
    assert "[1]" in p  # citation guidance references the numbering


def test_prompt_carries_temporal_contrast_instruction():
    # Answer-level temporal context: the prompt tells the model to contrast the current (open/"since")
    # value with a previous (closed) one when a claim shows a time interval. Kept soft (no rigid
    # template) — assert on the intent keywords, not exact prose.
    p = build_answer_prompt("Who is CEO?", _ctx())
    lowered = p.lower()
    assert "time" in lowered and "interval" in lowered
    assert "currently" in lowered and "previously" in lowered


def test_temporal_context_interval_reaches_the_prompt():
    # Integration: an assembled context carrying a valid-time interval flows into the synthesis prompt.
    ctx = ContextBlock(text="\nKnowledge graph:\n- Alice (person)\n    claim: Alice is CEO (since 2022)",
                       citations=[])
    p = build_answer_prompt("Who is CEO?", ctx)
    assert "Alice is CEO (since 2022)" in p
