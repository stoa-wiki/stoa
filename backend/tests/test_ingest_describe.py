from stoa.ingest.describe import build_describe_prompt, describe_source, DescribeResult
from stoa.providers.llm import FakeLLM


class _PromptRecordingLLM(FakeLLM):
    """FakeLLM that records the last prompt complete()/complete_structured saw."""
    def __init__(self, responses):
        super().__init__(responses=responses)
        self.last_prompt = ""

    def complete(self, prompt: str) -> str:
        self.last_prompt = prompt
        return super().complete(prompt)


def _json(description: str, genre: str) -> str:
    import json
    return json.dumps({"description": description, "genre": genre})


def test_describe_returns_description_and_genre_from_structured_call():
    llm = FakeLLM(responses=[_json("Acme's Q3 board minutes covering the budget vote.", "summary")])
    out = describe_source(llm, "Long markdown about the Q3 board meeting...",
                          brain_description="Company knowledge base",
                          known_entities=["Acme"], filename="q3.txt")
    assert isinstance(out, DescribeResult)
    assert out.description == "Acme's Q3 board minutes covering the budget vote."
    assert out.genre == "summary"


def test_describe_coerces_out_of_enum_genre_to_other():
    llm = FakeLLM(responses=[_json("A doc.", "memo")])  # 'memo' is not in the enum
    out = describe_source(llm, "body", brain_description="", known_entities=[], filename="f.txt")
    assert out.genre == "other"


def test_describe_fails_open_to_text_completion_when_structured_raises():
    class _Boom(FakeLLM):
        def complete_structured(self, prompt, *, schema, tool_name):
            raise ValueError("no tool calling on this model")
        def complete(self, prompt):  # the text fallback
            return "A tidy one-liner."
    # A transcript-shaped doc so sniff_genre supplies the genre on the fallback path.
    md = "Alice: hi\nBob: hello\nAlice: ready?\nBob: yes\n"
    out = describe_source(_Boom(responses=[]), md, brain_description="", known_entities=[],
                          filename="t.txt")
    assert out.description == "A tidy one-liner."
    assert out.genre == "transcript"  # from sniff_genre fallback


def test_describe_truncates_long_markdown_before_the_llm():
    llm = _PromptRecordingLLM(responses=[_json("ok", "other")])
    describe_source(llm, "X" * 10_000, brain_description="", known_entities=[],
                    filename="big.txt", max_chars=4000)
    assert "X" * 4001 not in llm.last_prompt
    assert "X" * 4000 in llm.last_prompt


def test_describe_prompt_includes_brain_context_and_known_entities():
    prompt = build_describe_prompt("body text", brain_description="All about Acme Corp",
                                   known_entities=["Acme", "Globex"], filename="m.txt",
                                   max_chars=4000)
    assert "Acme Corp" in prompt
    assert "Globex" in prompt
    assert "m.txt" in prompt


def test_describe_strips_whitespace_and_is_single_line():
    llm = FakeLLM(responses=[_json("  A tidy one-liner.  ", "other")])
    out = describe_source(llm, "body", brain_description="", known_entities=[], filename="f.txt")
    assert out.description == "A tidy one-liner."
