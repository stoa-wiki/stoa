"""Exit-gate prereq: `extraction_span` is an INGESTION-touching field — an A/B
that flips it MUST rebuild per arm (it changes the stored claim provenance), so it is registered in
eval/arms.py::_INGESTION_TOUCHING and classify_ingest_mode flips such an A/B to 'double'."""
from stoa.config import Settings
from stoa.eval.arms import ArmConfig, _INGESTION_TOUCHING, classify_ingest_mode


def test_extraction_span_is_registered_ingestion_touching():
    assert "extraction_span" in _INGESTION_TOUCHING


def test_extraction_span_diff_forces_double_ingest():
    a = ArmConfig(extraction_span=False)
    b = ArmConfig(extraction_span=True)
    mode, reason = classify_ingest_mode([a, b])
    assert mode == "double"
    assert "extraction_span" in reason


def test_identical_extraction_span_stays_single():
    mode, _ = classify_ingest_mode([ArmConfig(extraction_span=True),
                                    ArmConfig(extraction_span=True, graph_depth=2)])
    assert mode == "single"


def test_settings_default_extraction_span_on():
    assert Settings(_env_file=None).extraction_span is True
