from stoa.eval.arms import ArmConfig, classify_ingest_mode, _INGESTION_TOUCHING
from stoa.eval.fingerprint import compute_ingest_fingerprint


def test_contextual_is_ingestion_touching():
    assert "contextual_enabled" in _INGESTION_TOUCHING
    a = ArmConfig(contextual_enabled=False)
    b = ArmConfig(contextual_enabled=True)
    mode, _ = classify_ingest_mode([a, b])
    assert mode == "double"


def test_identical_contextual_stays_single():
    # two arms identical on contextual (and all ingestion fields) → single ingest
    mode, _ = classify_ingest_mode([ArmConfig(contextual_enabled=True),
                                    ArmConfig(contextual_enabled=True, graph_depth=2)])
    assert mode == "single"


def test_fingerprint_changes_with_contextual(tmp_path):
    (tmp_path / "d.md").write_text("hello world")
    common = dict(llm_provider="fake", describe_model_id="d", extract_model_id="x",
                  reconcile_model_id="r", embed_model_id="e")
    off = compute_ingest_fingerprint(str(tmp_path), contextual_enabled=False, **common)
    on = compute_ingest_fingerprint(str(tmp_path), contextual_enabled=True, **common)
    assert off.digest != on.digest


def test_identical_arms_are_single():
    a = ArmConfig(graph_depth=1, hybrid=True, reranker="")
    mode, reason = classify_ingest_mode([a, a])
    assert mode == "single"
    assert reason  # non-empty human-readable reason


def test_retrieval_only_diff_is_single():
    a = ArmConfig(graph_depth=1, hybrid=True, reranker="")
    b = ArmConfig(graph_depth=0, hybrid=False, reranker="local/x")
    mode, reason = classify_ingest_mode([a, b])
    assert mode == "single"


def test_embedder_diff_forces_double():
    a = ArmConfig(embed_model="titan")
    b = ArmConfig(embed_model="bge-m3")
    mode, reason = classify_ingest_mode([a, b])
    assert mode == "double"
    assert "embed" in reason.lower()  # reason names the ingestion-touching dim


def test_single_arm_is_single():
    mode, reason = classify_ingest_mode([ArmConfig(reranker="local/x")])
    assert mode == "single"


def test_ingestion_touching_diff_dominates_retrieval_diff():
    """An ingestion-touching diff forces double even when retrieval-time fields also differ."""
    a = ArmConfig(graph_depth=1, hybrid=True, embed_model="titan")
    b = ArmConfig(graph_depth=0, hybrid=False, embed_model="bge-m3")
    mode, reason = classify_ingest_mode([a, b])
    assert mode == "double"
    assert "embed" in reason.lower()


def test_chunk_target_tokens_diff_forces_double():
    a = ArmConfig(chunk_target_tokens=512)
    b = ArmConfig(chunk_target_tokens=768)
    mode, reason = classify_ingest_mode([a, b])
    assert mode == "double"
    assert "chunk_target_tokens" in reason


def test_chunk_overlap_diff_forces_double():
    a = ArmConfig(chunk_overlap_tokens=64)
    b = ArmConfig(chunk_overlap_tokens=0)
    mode, reason = classify_ingest_mode([a, b])
    assert mode == "double"


def test_retrieval_only_with_chunk_equal_is_single():
    a = ArmConfig(graph_depth=1, chunk_target_tokens=512, chunk_overlap_tokens=64)
    b = ArmConfig(graph_depth=0, chunk_target_tokens=512, chunk_overlap_tokens=64)
    mode, _ = classify_ingest_mode([a, b])
    assert mode == "single"


def test_content_aware_extraction_is_ingestion_touching():
    assert "content_aware_extraction" in _INGESTION_TOUCHING
    a = ArmConfig(content_aware_extraction=False)
    b = ArmConfig(content_aware_extraction=True)
    mode, _ = classify_ingest_mode([a, b])
    assert mode == "double"


def test_content_aware_extraction_moves_the_fingerprint(tmp_path):
    common = dict(llm_provider="bedrock", describe_model_id="d", extract_model_id="e",
                  reconcile_model_id="r", embed_model_id="m")
    off = compute_ingest_fingerprint(str(tmp_path), content_aware_extraction=False, **common)
    on = compute_ingest_fingerprint(str(tmp_path), content_aware_extraction=True, **common)
    assert off.digest != on.digest


def test_identical_content_aware_stays_single():
    # two arms identical on content_aware_extraction (and all ingestion fields) → single ingest
    mode, _ = classify_ingest_mode([ArmConfig(content_aware_extraction=True),
                                    ArmConfig(content_aware_extraction=True, graph_depth=2)])
    assert mode == "single"


def test_ppr_is_retrieval_time_so_arms_stay_single_ingest():
    from stoa.eval.arms import ArmConfig, classify_ingest_mode
    a = ArmConfig(ppr_enabled=False)
    b = ArmConfig(ppr_enabled=True)
    mode, _ = classify_ingest_mode([a, b])
    assert mode == "single"            # PPR is retrieval-time → reuse the frozen brain, no rebuild


def test_gate_is_retrieval_time_so_arms_stay_single_ingest():
    from stoa.eval.arms import ArmConfig, classify_ingest_mode
    a = ArmConfig(gate_enabled=False)
    b = ArmConfig(gate_enabled=True)
    mode, _ = classify_ingest_mode([a, b])
    assert mode == "single"            # gate is retrieval-time → reuse the frozen brain, no rebuild
