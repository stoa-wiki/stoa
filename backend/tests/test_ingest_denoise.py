from stoa.ingest.denoise import denoise_markdown
from stoa.providers.llm import FakeLLM


def test_denoise_returns_llm_rewrite():
    llm = FakeLLM(responses=["Alice joined Acme in 2020."])
    out = denoise_markdown(llm, "Page 1 of 3\nAlice joined Acme in 2020.\nSent from my iPhone", "an email")
    assert out == "Alice joined Acme in 2020."


def test_denoise_passes_context_into_prompt():
    captured = {}

    class CapturingLLM(FakeLLM):
        def complete(self, prompt: str) -> str:
            captured["prompt"] = prompt
            return "clean"

    out = denoise_markdown(CapturingLLM(responses=["clean"]), "noisy text", "meeting transcript")
    assert out == "clean"
    assert "meeting transcript" in captured["prompt"]
    assert "noisy text" in captured["prompt"]
