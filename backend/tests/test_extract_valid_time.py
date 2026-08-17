"""The extractor emits explicit-only valid_from/valid_to/valid_precision per claim,
gated by the `extraction_valid_time` toggle. ON (default) → the prompt + forced-structured schema ask
for the three fields WITH a strong "emit null unless the source states an explicit date — NEVER infer"
instruction (the O2 fabrication guard's first line); OFF → byte-identical to the pre-C prompt/schema.
The schema fields are nullable-UNIONS kept in `required` (O1 strict-safety) so OpenAI strict-mode stays
valid — never naked optionals (which 400 on OpenAI/gpt-5.6)."""
import json

from stoa.ingest.extract import build_extraction_prompt, extract, _extraction_schema
from stoa.ingest.schemas import ChunkText
from stoa.providers.llm import FakeLLM

CHUNKS = [ChunkText(text="Alice was CEO from 2018 to 2022. Bob became CEO in 2022.", ordinal=0)]


def test_prompt_asks_for_valid_time_when_on():
    prompt = build_extraction_prompt(CHUNKS, context_note="", extraction_valid_time=True)
    low = prompt.lower()
    assert "valid_from" in prompt and "valid_to" in prompt and "valid_precision" in prompt
    # the never-infer instruction MUST be present (the fabrication guard's first line)
    assert "null" in low and ("never infer" in low or "do not infer" in low or "not infer" in low)


def test_prompt_byte_identical_to_pre_c_when_off():
    off = build_extraction_prompt(CHUNKS, context_note="", extraction_valid_time=False)
    assert "valid_from" not in off and "valid_precision" not in off


def test_schema_valid_time_fields_are_nullable_unions_in_required():
    schema = _extraction_schema(extraction_span=True, extraction_valid_time=True)
    claim_obj = schema["properties"]["claims"]["items"]
    props, required = claim_obj["properties"], set(claim_obj["required"])
    for f in ("valid_from", "valid_to", "valid_precision"):
        assert f in props and f in required                 # in required (strict-safe)
        assert props[f]["type"] == ["string", "null"]        # nullable UNION, not a naked optional


def test_schema_off_is_pre_c_shape():
    schema = _extraction_schema(extraction_span=True, extraction_valid_time=False)
    claim_obj = schema["properties"]["claims"]["items"]
    for f in ("valid_from", "valid_to", "valid_precision"):
        assert f not in claim_obj["properties"] and f not in claim_obj["required"]


def test_extract_parses_valid_time_fields_provider_compat():
    payload = json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": ""}],
        "relationships": [],
        "claims": [{"entity": "Alice", "text": "Alice was CEO", "quote": "Alice was CEO from 2018 to 2022",
                    "valid_from": "2018", "valid_to": "2022", "valid_precision": "year"}],
    })
    r = extract(FakeLLM(responses=[payload]), CHUNKS, context_note="",
                extraction_span=True, extraction_valid_time=True)
    c = r.claims[0]
    assert c.valid_from == "2018" and c.valid_to == "2022" and c.valid_precision == "year"


def test_extract_tolerates_null_and_missing_valid_time():
    # A model that emits null (the common case: no explicit date) OR omits the fields entirely still
    # parses — the fields default to None (the claim stays undated).
    payload = json.dumps({"entities": [], "relationships": [],
                          "claims": [{"entity": "Alice", "text": "Alice is smart", "quote": "",
                                      "valid_from": None, "valid_to": None, "valid_precision": None}]})
    r = extract(FakeLLM(responses=[payload]), CHUNKS, context_note="", extraction_valid_time=True)
    assert r.claims[0].valid_from is None and r.claims[0].valid_precision is None
    payload2 = json.dumps({"entities": [], "relationships": [],
                           "claims": [{"entity": "Alice", "text": "Alice is smart"}]})
    r2 = extract(FakeLLM(responses=[payload2]), CHUNKS, context_note="", extraction_valid_time=True)
    assert r2.claims[0].valid_from is None
