"""Guard the canonical stage ids against accidental drift. The frontend mirrors these in
frontend/src/api/stages.ts; if you change the list here, update that file too (and this
checked-in expectation)."""
from stoa.ingest.stages import (
    ALL_STAGE_IDS, ANALYZE_REVIEW_STAGES, ANALYZE_STAGES, COMMIT_STAGES, REANALYZE_STAGES,
)

# The contract, spelled out literally so a change to stages.py fails loudly here.
EXPECTED = [
    "store_raw", "convert", "describe", "denoise", "chunk", "contextualize", "extract",
    "reconcile", "render_pages", "staging", "load_staged", "embed",
]


def test_all_stage_ids_match_contract():
    assert ALL_STAGE_IDS == EXPECTED


def test_per_kind_sequences_only_use_known_ids():
    known = set(ALL_STAGE_IDS)
    for seq in (ANALYZE_STAGES, ANALYZE_REVIEW_STAGES, COMMIT_STAGES, REANALYZE_STAGES):
        assert set(seq) <= known
        assert len(seq) == len(set(seq))  # no duplicates within a sequence


def test_analyze_auto_ends_in_embed_review_ends_in_staging():
    assert ANALYZE_STAGES[-1] == "embed"
    assert ANALYZE_REVIEW_STAGES[-1] == "staging"
    assert COMMIT_STAGES == ["load_staged", "embed"]


def test_describe_runs_after_convert_before_denoise_in_analyze():
    assert ANALYZE_STAGES.index("describe") == ANALYZE_STAGES.index("convert") + 1
    assert ANALYZE_STAGES.index("describe") < ANALYZE_STAGES.index("denoise")
    assert ANALYZE_REVIEW_STAGES.index("describe") == ANALYZE_REVIEW_STAGES.index("convert") + 1


def test_contextualize_runs_after_chunk_before_extract_in_analyze():
    assert ANALYZE_STAGES.index("contextualize") == ANALYZE_STAGES.index("chunk") + 1
    assert ANALYZE_STAGES.index("contextualize") < ANALYZE_STAGES.index("extract")
    assert ANALYZE_REVIEW_STAGES.index("contextualize") == ANALYZE_REVIEW_STAGES.index("chunk") + 1
