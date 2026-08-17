from stoa.config import Settings


def test_defaults_are_local_friendly():
    s = Settings(_env_file=None)
    assert s.storage_provider == "filesystem"
    assert s.llm_provider == "fake"
    assert s.database_url.startswith("postgresql")


def test_retrieval_defaults():
    s = Settings(_env_file=None)
    # Default graph traversal depth stays 1 (single hop) — opt into deeper traversal explicitly.
    assert s.retrieval_graph_depth == 1
    assert s.retrieval_seed_k == 8


def test_retrieval_env_overrides(monkeypatch):
    monkeypatch.setenv("STOA_RETRIEVAL_GRAPH_DEPTH", "3")
    monkeypatch.setenv("STOA_RETRIEVAL_SEED_K", "12")
    s = Settings(_env_file=None)
    assert s.retrieval_graph_depth == 3
    assert s.retrieval_seed_k == 12


def test_resolution_thresholds_have_conservative_defaults():
    s = Settings(_env_file=None)
    # auto-accept (pre-select "merge") is stricter than the show-as-candidate threshold
    assert s.resolution_candidate_k == 5
    assert s.resolution_suggest_distance == 0.25
    assert s.resolution_autoaccept_distance == 0.10
    assert s.resolution_autoaccept_distance < s.resolution_suggest_distance


def test_resolution_env_overrides(monkeypatch):
    monkeypatch.setenv("STOA_RESOLUTION_CANDIDATE_K", "8")
    monkeypatch.setenv("STOA_RESOLUTION_SUGGEST_DISTANCE", "0.30")
    monkeypatch.setenv("STOA_RESOLUTION_AUTOACCEPT_DISTANCE", "0.05")
    s = Settings(_env_file=None)
    assert s.resolution_candidate_k == 8
    assert s.resolution_suggest_distance == 0.30
    assert s.resolution_autoaccept_distance == 0.05


def test_ingest_resilience_settings_defaults():
    from stoa.config import Settings
    s = Settings(_env_file=None)
    assert s.ingest_max_attempts == 3
    assert s.ingest_retry_backoff_base == 1.0
    assert s.ingest_retry_backoff_cap == 20.0
    assert s.ingest_job_heartbeat_interval == 30.0
    assert s.ingest_job_stale_after == 120.0
    assert s.ingest_recovery_sweep_interval == 60.0


def test_ingest_describe_max_chars_default():
    s = Settings(_env_file=None)
    assert s.ingest_describe_max_chars == 4000


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("STOA_STORAGE_PROVIDER", "s3")
    monkeypatch.setenv("STOA_LLM_PROVIDER", "bedrock")
    monkeypatch.setenv("STOA_S3_BUCKET", "my-bucket")
    monkeypatch.setenv("STOA_BEDROCK_MODEL_ID", "anthropic.claude-opus-4-8")
    s = Settings(_env_file=None)
    assert s.storage_provider == "s3"
    assert s.llm_provider == "bedrock"
    assert s.s3_bucket == "my-bucket"
    assert s.bedrock_model_id == "anthropic.claude-opus-4-8"


def test_static_dir_defaults_to_none(monkeypatch):
    monkeypatch.delenv("STOA_STATIC_DIR", raising=False)
    from stoa.config import Settings
    assert Settings().static_dir is None


def test_static_dir_reads_env(monkeypatch):
    monkeypatch.setenv("STOA_STATIC_DIR", "/app/static")
    from stoa.config import Settings
    assert Settings().static_dir == "/app/static"


def test_hybrid_retrieval_defaults():
    from stoa.config import Settings
    s = Settings()
    assert s.retrieval_hybrid is True          # always-on by default (invisible)
    assert s.retrieval_candidate_k == 50        # wide per-signal pool
    assert s.retrieval_seed_k == 8              # unchanged final count that gates the walk
