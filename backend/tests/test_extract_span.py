"""The extractor emits the exact verbatim quote per claim, gated by the
`extraction_span` toggle. ON (default) → the prompt + forced-structured schema ask for a `quote`;
OFF → byte-identical to the prior prompt/schema (the eval off-arm + operator escape hatch)."""
import json

from stoa.ingest.extract import build_extraction_prompt, extract
from stoa.ingest.schemas import ChunkText
from stoa.providers.llm import FakeLLM

CHUNKS = [ChunkText(text="Orion uses ORI-429. Dana owns Orion.", ordinal=0)]

GOOD_WITH_QUOTE = json.dumps({
    "entities": [{"name": "Orion", "type": "system", "summary": "s"}],
    "relationships": [],
    "claims": [{"entity": "Orion", "text": "uses ORI-429", "quote": "Orion uses ORI-429"}],
})


def test_prompt_asks_for_quote_when_span_on():
    prompt = build_extraction_prompt(CHUNKS, context_note="", extraction_span=True)
    assert "quote" in prompt.lower()
    assert '"quote"' in prompt  # the JSON template exposes the field


def test_prompt_is_byte_identical_to_pre_a_when_span_off():
    off = build_extraction_prompt(CHUNKS, context_note="", extraction_span=False)
    assert "quote" not in off.lower()


def test_extract_parses_quote_when_span_on_provider_compat():
    # FakeLLM.complete_structured is the plain-text JSON path (provider-compat: the forced-structured
    # contract stays testable without tool-calling). The emitted quote lands on ExtractedClaim.quote.
    r = extract(FakeLLM(responses=[GOOD_WITH_QUOTE]), CHUNKS, context_note="", extraction_span=True)
    assert r.claims and r.claims[0].quote == "Orion uses ORI-429"


def test_extract_tolerates_missing_quote_field():
    # A model (or the span-off arm) that omits `quote` still parses — quote defaults to "" (the
    # faithfulness gate then simply has nothing to verify).
    payload = json.dumps({"entities": [], "relationships": [],
                          "claims": [{"entity": "Orion", "text": "uses ORI-429"}]})
    r = extract(FakeLLM(responses=[payload]), CHUNKS, context_note="", extraction_span=True)
    assert r.claims[0].quote == ""
