"""Functional exit-gate RUN_EVAL prerequisite HOOKS in eval/arms.py (spec prereqs #1/#2, classification
layer — the load-bearing part that de-confounds the orchestrator's G1/G2 real-Bedrock ablations):

  * G2 `reconcile_contradiction_prefilter` is INGESTION-touching (it changes which contradictions are
    flagged -> supersession -> the stored graph), so an A/B that flips it MUST rebuild per arm ('double').
  * G1 `seed_vector` is RETRIEVAL-time (it only changes how a built brain is queried), so a seed-vector
    on/off A/B stays a single shared ingest ('single') — the de-confounded single-ingest McNemar proof.
"""
from stoa.eval.arms import ArmConfig, _INGESTION_TOUCHING, classify_ingest_mode


def test_g2_prefilter_is_registered_ingestion_touching():
    assert "reconcile_contradiction_prefilter" in _INGESTION_TOUCHING


def test_g2_prefilter_diff_forces_double_ingest():
    a = ArmConfig(reconcile_contradiction_prefilter=False)
    b = ArmConfig(reconcile_contradiction_prefilter=True)
    mode, reason = classify_ingest_mode([a, b])
    assert mode == "double"
    assert "reconcile_contradiction_prefilter" in reason


def test_g1_seed_vector_is_retrieval_time_not_ingestion_touching():
    assert "seed_vector" not in _INGESTION_TOUCHING


def test_g1_seed_vector_diff_stays_single_ingest():
    a = ArmConfig(seed_vector=True)
    b = ArmConfig(seed_vector=False)
    mode, _ = classify_ingest_mode([a, b])
    assert mode == "single"
