from stoa.ingest.schemas import (
    ExtractedEntity, ExtractedRelationship, ExtractedClaim, ExtractionResult,
    ChunkText, WritePlan, PageDraft, IngestDigest,
)


def test_extraction_result_roundtrips_json():
    r = ExtractionResult(
        entities=[ExtractedEntity(name="Alice", type="person", summary="Engineer")],
        relationships=[ExtractedRelationship(source="Alice", target="Acme", relation="works_at")],
        claims=[ExtractedClaim(entity="Alice", text="Alice joined Acme in 2020")],
    )
    dumped = r.model_dump_json()
    again = ExtractionResult.model_validate_json(dumped)
    assert again.entities[0].name == "Alice"
    assert again.relationships[0].relation == "works_at"
    assert again.claims[0].text == "Alice joined Acme in 2020"


def test_digest_counts():
    d = IngestDigest(new_entities=2, updated_entities=1, new_claims=3,
                     contradictions=0, pages_written=4)
    assert d.new_entities == 2 and d.pages_written == 4
