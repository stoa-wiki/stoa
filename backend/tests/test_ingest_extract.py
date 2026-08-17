import json

from stoa.ingest.extract import extract, build_extraction_prompt
from stoa.ingest.schemas import ChunkText
from stoa.providers.llm import FakeLLM


def _fake_json():
    return json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Engineer at Acme"}],
        "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
        "claims": [{"entity": "Alice", "text": "Alice joined Acme in 2020"}],
    })


def test_extract_parses_llm_json():
    llm = FakeLLM(responses=[_fake_json()])
    chunks = [ChunkText(text="Alice joined Acme in 2020.", ordinal=0)]
    result = extract(llm, chunks, "company notes")
    assert result.entities[0].name == "Alice"
    assert result.relationships[0].relation == "works_at"
    assert result.claims[0].text == "Alice joined Acme in 2020"


def test_extract_tolerates_json_in_code_fence():
    fenced = "```json\n" + _fake_json() + "\n```"
    llm = FakeLLM(responses=[fenced])
    result = extract(llm, [ChunkText(text="x", ordinal=0)], "notes")
    assert result.entities[0].name == "Alice"


def test_prompt_includes_chunk_and_context():
    p = build_extraction_prompt([ChunkText(text="ACME_TEXT", ordinal=0)], "CTX_NOTE")
    assert "ACME_TEXT" in p and "CTX_NOTE" in p


def test_prompt_includes_brain_description_and_known_entities():
    p = build_extraction_prompt(
        [ChunkText(text="X", ordinal=0)], "ctx",
        brain_description="A CRM knowledge base",
        known_entities=["Globex", "Bob Smith"],
    )
    assert "A CRM knowledge base" in p
    assert "Globex" in p and "Bob Smith" in p
    # the per-upload context note and chunk text are still present
    assert "ctx" in p and "X" in p


def test_prompt_without_description_falls_back_cleanly():
    p = build_extraction_prompt([ChunkText(text="X", ordinal=0)], "ctx")
    # no brain description / known entities supplied: prompt still renders, no None/[] leak
    assert "None" not in p and "[]" not in p
    assert "X" in p and "ctx" in p


def test_extract_raises_extraction_error_on_malformed_json():
    import pytest
    from stoa.ingest.extract import ExtractionError
    from stoa.providers.llm import FakeLLM
    llm = FakeLLM(responses=["this is not json at all"])
    with pytest.raises(ExtractionError):
        extract(llm, [ChunkText(text="x", ordinal=0)], "notes")


def test_prompt_includes_genre_guidance_and_source_description():
    p = build_extraction_prompt(
        [ChunkText(text="BODY", ordinal=0)], "ctx",
        source_description="Weekly standup recording",
        genre="transcript",
    )
    assert "Weekly standup recording" in p
    assert "speaker" in p.lower()  # transcript guidance leaked into the prompt
    assert "BODY" in p


def test_prompt_omits_guidance_block_when_genre_and_desc_empty():
    # byte-identical to the no-genre prompt: no stray label, no None/[] leak
    p = build_extraction_prompt([ChunkText(text="X", ordinal=0)], "ctx")
    assert "None" not in p and "[]" not in p
    assert "transcript" not in p.lower()
    assert "Weekly standup" not in p


def test_prompt_other_genre_adds_no_guidance():
    p_other = build_extraction_prompt([ChunkText(text="X", ordinal=0)], "ctx", genre="other")
    p_plain = build_extraction_prompt([ChunkText(text="X", ordinal=0)], "ctx")
    assert p_other == p_plain  # 'other' → empty guidance → identical prompt


def test_prompt_includes_source_description_without_genre():
    p = build_extraction_prompt([ChunkText(text="X", ordinal=0)], "ctx",
                                source_description="Quarterly review notes")
    assert "Quarterly review notes" in p
    assert "speaker" not in p.lower()  # no genre guidance
