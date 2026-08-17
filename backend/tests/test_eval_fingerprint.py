import stoa.eval.fingerprint as fp_mod
from stoa.eval.fingerprint import compute_ingest_fingerprint, diff_components


def _corpus(tmp_path, files: dict[str, str]):
    d = tmp_path / "corpus"; d.mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        (d / name).write_text(body)
    return str(d)


def _fp(corpus_dir, **over):
    kw = dict(llm_provider="bedrock", describe_model_id="haiku", extract_model_id="opus",
              reconcile_model_id="opus", embed_model_id="titan",
              chunk_target_tokens=512, chunk_overlap_tokens=64)
    kw.update(over)
    return compute_ingest_fingerprint(corpus_dir, **kw)


def test_fingerprint_is_stable_for_identical_inputs(tmp_path):
    c = _corpus(tmp_path, {"a.md": "alpha", "b.md": "beta"})
    assert _fp(c).digest == _fp(c).digest
    assert isinstance(_fp(c).digest, str) and len(_fp(c).digest) == 64  # sha256 hex


def test_fingerprint_changes_when_a_corpus_file_changes(tmp_path):
    c1 = _corpus(tmp_path, {"a.md": "alpha"})
    before = _fp(c1).digest
    (tmp_path / "corpus" / "a.md").write_text("ALPHA-CHANGED")
    assert _fp(c1).digest != before


def test_fingerprint_changes_when_a_corpus_file_added_or_removed(tmp_path):
    base = _fp(_corpus(tmp_path, {"a.md": "alpha"})).digest
    two = _fp(_corpus(tmp_path / "x", {"a.md": "alpha", "b.md": "beta"})).digest
    assert base != two


def test_fingerprint_ignores_non_supported_files(tmp_path):
    c = _corpus(tmp_path, {"a.md": "alpha"})
    before = _fp(c).digest
    (tmp_path / "corpus" / "notes.log").write_text("ignore me")  # not in _SUPPORTED
    assert _fp(c).digest == before


def test_fingerprint_changes_when_model_identity_changes(tmp_path):
    c = _corpus(tmp_path, {"a.md": "alpha"})
    assert _fp(c, embed_model_id="titan").digest != _fp(c, embed_model_id="bge-m3").digest
    assert _fp(c, llm_provider="bedrock").digest != _fp(c, llm_provider="openai").digest
    # The bug this guards: ingestion uses the describe/extract/reconcile tiers (NOT chat), so each
    # ingest-time tier must move the digest independently. Changing the EXTRACT model is the key
    # regression — it alters the built graph and MUST invalidate the reuse fingerprint.
    assert _fp(c, describe_model_id="haiku").digest != _fp(c, describe_model_id="opus").digest
    assert _fp(c, extract_model_id="opus").digest != _fp(c, extract_model_id="sonnet").digest
    assert _fp(c, reconcile_model_id="opus").digest != _fp(c, reconcile_model_id="sonnet").digest


def test_fingerprint_changes_when_chunk_target_tokens_changes(tmp_path):
    c = _corpus(tmp_path, {"a.md": "alpha"})
    assert _fp(c, chunk_target_tokens=512).digest != _fp(c, chunk_target_tokens=768).digest


def test_fingerprint_changes_when_chunk_overlap_changes(tmp_path):
    c = _corpus(tmp_path, {"a.md": "alpha"})
    assert _fp(c, chunk_overlap_tokens=64).digest != _fp(c, chunk_overlap_tokens=0).digest


def test_fingerprint_changes_when_ingest_code_changes(tmp_path, monkeypatch):
    c = _corpus(tmp_path, {"a.md": "alpha"})
    real = fp_mod._hash_ingest_code()
    assert isinstance(real, str) and len(real) == 64
    before = _fp(c).digest
    # Simulate an ingestion-code edit by stubbing the package hash → digest must move.
    monkeypatch.setattr(fp_mod, "_hash_ingest_code", lambda: "0" * 64)
    assert _fp(c).digest != before


def test_components_are_recorded_for_human_debugging(tmp_path):
    c = _corpus(tmp_path, {"a.md": "alpha"})
    comp = _fp(c).components
    assert set(comp) == {"corpus", "ingest_code", "llm_provider", "describe_model_id",
                         "extract_model_id", "reconcile_model_id", "embed_model_id",
                         "chunk_target_tokens", "chunk_overlap_tokens", "contextual_enabled",
                         "content_aware_extraction", "extraction_span", "extraction_valid_time",
                         "extraction_type_prior"}


def test_diff_components_names_what_changed():
    assert diff_components({"a": 1, "b": 2}, {"a": 1, "b": 9}) == ["b"]
    assert diff_components({"a": 1, "b": 2}, {"a": 1, "b": 2}) == []       # identical → none
    assert diff_components({"a": 1, "b": 2}, {"a": 1}) == ["b"]            # missing key counts as differing
    assert diff_components({"a": 1}, {"a": 1, "b": 2}) == ["b"]            # symmetric
    assert diff_components({"a": 1, "b": 2}, {"a": 9, "b": 9}) == ["a", "b"]  # sorted


def test_supported_extensions_match_corpus():
    """fingerprint must hash exactly the files corpus.py ingests — guard against drift."""
    from stoa.eval import corpus, fingerprint
    assert fingerprint._SUPPORTED == corpus._SUPPORTED


def test_different_corpus_dirs_yield_different_fingerprints(tmp_path):
    """Pointing the harness at corpus_multihop/ must change the ingest fingerprint vs the old
    corpus, so --reuse-brain correctly rebuilds for the new gate corpus (no silent stale reuse)."""
    a = _corpus(tmp_path / "a", {"doc.md": "Aurora is the system of record for Orion."})
    b = _corpus(tmp_path / "b", {"doc.md": "Completely different corpus content here."})
    assert _fp(a).digest != _fp(b).digest
