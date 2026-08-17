import pytest

from stoa.ingest.extract import extract, ExtractionError
from stoa.ingest.schemas import ChunkText
from stoa.providers.errors import ProviderError
from stoa.providers.llm import LLMProvider


class _StructuredFake(LLMProvider):
    """complete_structured succeeds immediately (Layer-1 happy path)."""
    def __init__(self, payload): self._payload = payload
    def stream(self, prompt): yield ""
    def embed(self, text): return [0.0]
    @property
    def inference_model_id(self): return "fake"
    @property
    def embedding_model_id(self): return "fake"
    def complete_structured(self, prompt, *, schema, tool_name):
        return self._payload


class _FlakyThenGood(LLMProvider):
    """Raises ValueError `fails` times, then returns a valid payload (Layer-2 repair-retry)."""
    def __init__(self, fails, payload):
        self._left = fails; self._payload = payload; self.calls = 0
    def stream(self, prompt): yield ""
    def embed(self, text): return [0.0]
    @property
    def inference_model_id(self): return "fake"
    @property
    def embedding_model_id(self): return "fake"
    def complete_structured(self, prompt, *, schema, tool_name):
        self.calls += 1
        if self._left > 0:
            self._left -= 1
            raise ValueError("bad json")
        return self._payload


CHUNKS = [ChunkText(text="Orion uses ORI-429. Dana owns Orion.", ordinal=0)]
GOOD = {"entities": [{"name": "Orion", "type": "system", "summary": "s"}],
        "relationships": [], "claims": [{"entity": "Orion", "text": "uses ORI-429"}]}


def test_extract_uses_structured_output():
    r = extract(_StructuredFake(GOOD), CHUNKS, context_note="", brain_description="")
    assert any(e.name == "Orion" for e in r.entities)
    assert any("ORI-429" in c.text for c in r.claims)


def test_extract_repair_retries_then_succeeds():
    llm = _FlakyThenGood(fails=1, payload=GOOD)
    r = extract(llm, CHUNKS, context_note="", repair_attempts=2)
    assert llm.calls == 2  # one failure + one success
    assert r.entities


def test_extract_raises_after_exhausting_repairs():
    llm = _FlakyThenGood(fails=99, payload=GOOD)  # never succeeds
    with pytest.raises(ExtractionError):
        extract(llm, CHUNKS, context_note="", repair_attempts=2)


def test_extract_no_repair_when_attempts_zero():
    """repair_attempts=0 ⇒ exactly one structured call, raise on failure (no retry)."""
    llm = _FlakyThenGood(fails=99, payload=GOOD)
    with pytest.raises(ExtractionError):
        extract(llm, CHUNKS, context_note="", repair_attempts=0)
    assert llm.calls == 1


class _AlwaysProviderError(LLMProvider):
    """Simulates a provider outage: complete_structured raises ProviderError every time."""
    def stream(self, prompt): yield ""
    def embed(self, text): return [0.0]
    @property
    def inference_model_id(self): return "fake"
    @property
    def embedding_model_id(self): return "fake"
    def complete_structured(self, prompt, *, schema, tool_name):
        raise ProviderError("bedrock unreachable")


def test_extract_propagates_provider_error_without_retry():
    """A genuine provider outage must propagate as ProviderError — NOT be swallowed and wasted on
    bad-JSON repair-retries (ProviderError is not a ValueError, so the repair except can't catch it)."""
    llm = _AlwaysProviderError()
    with pytest.raises(ProviderError):
        extract(llm, CHUNKS, context_note="", repair_attempts=2)
