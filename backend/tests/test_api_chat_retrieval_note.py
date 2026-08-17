from stoa.api.schemas import AnswerOut


def test_answer_out_has_retrieval_note_field():
    a = AnswerOut(text="x", retrieval_note="hybrid + reranked (local)")
    assert a.retrieval_note == "hybrid + reranked (local)"
    assert AnswerOut(text="x").retrieval_note == ""
