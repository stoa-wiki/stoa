from stoa.providers.llm import FakeLLM


def test_fake_complete_cached_is_deterministic_and_does_not_consume_queue():
    llm = FakeLLM(responses=["SCRIPTED-1", "SCRIPTED-2"])
    a = llm.complete_cached(document="DOC", instruction="situate chunk X")
    b = llm.complete_cached(document="DOC", instruction="situate chunk X")
    assert a == b and a != ""                       # deterministic, non-empty
    # queue untouched: the next stream() still yields the first scripted response
    assert "".join(llm.stream("p")) == "SCRIPTED-1"
