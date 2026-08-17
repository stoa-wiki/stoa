"""Exit-gate prereq: BOTH ingestion-touching flags an A/B can flip
(`extraction_valid_time` for the valid-time feature, and `extraction_span` for the span feature — which the
span work registered ONLY in _INGESTION_TOUCHING, missing from the reuse-brain fingerprint) must key the reuse-brain fingerprint AND
force a double-ingest, or an A/B silently scores a STALE frozen brain. This guards both."""
from stoa.config import Settings
from stoa.eval.arms import ArmConfig, _INGESTION_TOUCHING, classify_ingest_mode
from stoa.eval.fingerprint import compute_ingest_fingerprint


def _corpus(tmp_path):
    d = tmp_path / "corpus"; d.mkdir(parents=True, exist_ok=True)
    (d / "a.md").write_text("alpha")
    return str(d)


def _fp(corpus_dir, **over):
    kw = dict(llm_provider="bedrock", describe_model_id="haiku", extract_model_id="opus",
              reconcile_model_id="opus", embed_model_id="titan")
    kw.update(over)
    return compute_ingest_fingerprint(corpus_dir, **kw)


# ── arms: extraction_valid_time is ingestion-touching (an A/B that flips it must rebuild per arm) ─────
def test_extraction_valid_time_is_registered_ingestion_touching():
    assert "extraction_valid_time" in _INGESTION_TOUCHING


def test_extraction_valid_time_diff_forces_double_ingest():
    mode, reason = classify_ingest_mode([ArmConfig(extraction_valid_time=False),
                                         ArmConfig(extraction_valid_time=True)])
    assert mode == "double" and "extraction_valid_time" in reason


def test_settings_default_extraction_valid_time_on():
    assert Settings(_env_file=None).extraction_valid_time is True


# ── fingerprint: BOTH extraction_valid_time (C) AND extraction_span (A) move the reuse digest ─────────
def test_fingerprint_changes_when_extraction_valid_time_changes(tmp_path):
    c = _corpus(tmp_path)
    assert _fp(c, extraction_valid_time=True).digest != _fp(c, extraction_valid_time=False).digest


def test_fingerprint_changes_when_extraction_span_changes(tmp_path):
    # A registered extraction_span only in _INGESTION_TOUCHING; C adds it to the fingerprint too, so a
    # span A/B can't reuse a stale frozen brain.
    c = _corpus(tmp_path)
    assert _fp(c, extraction_span=True).digest != _fp(c, extraction_span=False).digest


def test_fingerprint_components_include_both_flags(tmp_path):
    comp = _fp(_corpus(tmp_path)).components
    assert "extraction_span" in comp and "extraction_valid_time" in comp
