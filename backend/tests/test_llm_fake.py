from stoa.providers.llm import FakeLLM


def test_fake_reports_model_ids():
    llm = FakeLLM(responses=[])
    assert llm.inference_model_id == "fake-inference"
    assert llm.embedding_model_id == "fake-embedding"


def test_complete_returns_scripted_response():
    llm = FakeLLM(responses=["hello"])
    assert llm.complete("any prompt") == "hello"


def test_complete_cycles_through_scripted_responses():
    llm = FakeLLM(responses=["a", "b"])
    assert llm.complete("p1") == "a"
    assert llm.complete("p2") == "b"
    assert llm.complete("p3") == "a"  # wraps


def test_embed_returns_fixed_dimension_vector():
    llm = FakeLLM(responses=[], embed_dim=8)
    vec = llm.embed("text")
    assert len(vec) == 8
    assert all(isinstance(x, float) for x in vec)


def test_embed_is_deterministic_for_same_text():
    llm = FakeLLM(responses=[], embed_dim=8)
    assert llm.embed("same") == llm.embed("same")
    assert llm.embed("a") != llm.embed("b")


def test_stream_yields_chunks_that_rejoin_to_response():
    llm = FakeLLM(responses=["Hello answer."])
    chunks = list(llm.stream("any prompt"))
    assert len(chunks) >= 2                      # actually streamed, not one blob
    assert "".join(chunks) == "Hello answer."    # lossless


def test_complete_equals_joined_stream_byte_identical():
    # complete() is now derived from stream(); must equal the scripted response exactly.
    llm = FakeLLM(responses=["A multi word response."])
    assert llm.complete("p") == "A multi word response."


def test_stream_empty_when_no_responses():
    llm = FakeLLM(responses=[])
    assert list(llm.stream("p")) == []
    assert llm.complete("p") == ""


def test_stream_cycles_through_scripted_responses():
    llm = FakeLLM(responses=["a", "b"])
    assert "".join(llm.stream("p1")) == "a"
    assert "".join(llm.stream("p2")) == "b"
    assert "".join(llm.stream("p3")) == "a"  # wraps


def test_fake_for_task_returns_a_provider():
    from stoa.providers.models import Task
    llm = FakeLLM(responses=["x"])
    bound = llm.for_task(Task.EXTRACT)
    # FakeLLM.for_task returns a usable provider (itself is fine — it's deterministic)
    assert bound.complete("p") == "x"
    assert bound.embedding_model_id == "fake-embedding"


def test_fake_for_embedder_returns_self():
    from stoa.providers.models import Task  # noqa: F401 (import parity with for_task test)
    llm = FakeLLM(responses=["x"])
    bound = llm.for_embedder("anything/at-all")
    assert bound.embed("hello") == llm.embed("hello")  # deterministic, model-agnostic
