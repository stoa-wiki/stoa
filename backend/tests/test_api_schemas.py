from stoa.api.schemas import (
    BrainCreate, BrainOut, IngestOut, AskRequest, AnswerOut, CitationOut,
)


def test_brain_create_defaults():
    bc = BrainCreate(name="Work")
    assert bc.name == "Work" and bc.description == ""


def test_ask_request_combined_brains_and_flags():
    r = AskRequest(question="hi?", also_brain_ids=["b2"], file_back=True, title="T")
    assert r.also_brain_ids == ["b2"] and r.file_back is True and r.title == "T"


def test_answer_out_shape():
    a = AnswerOut(text="ans [1]", citations=[CitationOut(n=1, source_title="notes.txt", ref="chunk:x")])
    assert a.citations[0].n == 1
