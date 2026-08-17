from stoa.retrieval.schemas import RetrievalTrace, SeedChunk, TraceConcept


def test_trace_has_seed_chunk_texts_default_empty():
    t = RetrievalTrace()
    assert t.seed_chunk_texts == []


def test_seed_chunk_carries_text_and_source_title():
    sc = SeedChunk(source_title="orion-spec.md", text="Aurora stays the system of record.")
    t = RetrievalTrace(seed_chunk_texts=[sc])
    assert t.seed_chunk_texts[0].text.startswith("Aurora")
    assert t.seed_chunk_texts[0].source_title == "orion-spec.md"


def test_seed_chunk_brain_attribution_defaults_empty():
    # round-4: SeedChunk gained brain_id/brain_name for the multi-brain trace view; both default ""
    # so the eval path (which doesn't set them) is unaffected.
    sc = SeedChunk(source_title="orion-spec.md", text="Aurora stays the system of record.")
    assert sc.brain_id == "" and sc.brain_name == ""
    sc2 = SeedChunk(source_title="t", text="x", brain_id="b1", brain_name="Work")
    assert sc2.brain_id == "b1" and sc2.brain_name == "Work"


def test_trace_concept_carries_name_type_and_brain():
    c = TraceConcept(name="Aurora", type="project", brain_id="b1", brain_name="Work")
    assert c.name == "Aurora" and c.type == "project"
    assert c.brain_id == "b1" and c.brain_name == "Work"
    # default type=entity, brain fields empty
    assert TraceConcept(name="X").type == "entity"


def test_trace_concepts_default_empty():
    assert RetrievalTrace().concepts == []
