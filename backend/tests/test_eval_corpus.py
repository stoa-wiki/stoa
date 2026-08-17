import json

from stoa.config import Settings
from stoa.providers.llm import FakeLLM
from stoa.eval.corpus import ingest_corpus, teardown_brain
from stoa.models import Brain, Source


def _extraction_json():
    return json.dumps({
        "entities": [{"name": "Acme", "type": "org", "summary": "A company"}],
        "relationships": [],
        "claims": [{"entity": "Acme", "text": "Acme is based in Seattle"}],
    })


def test_ingest_corpus_creates_brain_and_source_map(db_session, tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "acme-intro.md").write_text("Acme is based in Seattle. It builds widgets.")
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))

    # FakeLLM scripted so each ingested file gets the same extraction JSON
    result = ingest_corpus(session=db_session, settings=settings,
                           llm=FakeLLM(responses=[_extraction_json()] * 4),
                           corpus_dir=str(corpus), brain_name="eval-corpus")
    db_session.flush()

    assert db_session.query(Brain).filter_by(id=result.brain_id).one()
    # maps the source label (filename) → the persisted Source id
    assert "acme-intro.md" in result.source_id_by_label
    src_id = result.source_id_by_label["acme-intro.md"]
    assert db_session.query(Source).filter_by(id=src_id, brain_id=result.brain_id).one()


def test_ingest_corpus_isolates_a_failing_document(db_session, tmp_path, monkeypatch):
    """One document's ingest failure must NOT abort the whole eval batch: it is skipped loudly
    (recorded in result.skipped) and the other documents still ingest."""
    import stoa.eval.corpus as corpus_mod
    from stoa.ingest.extract import ExtractionError

    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "good-a.md").write_text("Acme is based in Seattle.")
    (corpus / "bad.md").write_text("This document will fail extraction.")
    (corpus / "good-b.md").write_text("Globex builds gadgets in Denver.")
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))

    real_ingest = corpus_mod.ingest
    def _ingest_or_fail(*args, **kwargs):
        if kwargs.get("filename") == "bad.md":
            raise ExtractionError("simulated malformed extraction for bad.md")
        return real_ingest(*args, **kwargs)
    monkeypatch.setattr(corpus_mod, "ingest", _ingest_or_fail)

    result = ingest_corpus(session=db_session, settings=settings,
                           llm=FakeLLM(responses=[_extraction_json()] * 6),
                           corpus_dir=str(corpus), brain_name="eval-corpus")
    db_session.flush()

    # the failing doc is recorded as skipped; the good docs ingested
    assert "bad.md" in result.skipped
    assert "good-a.md" in result.source_id_by_label
    assert "good-b.md" in result.source_id_by_label
    assert "bad.md" not in result.source_id_by_label


def test_ingest_corpus_retries_transient_then_succeeds(db_session, tmp_path, monkeypatch):
    """A transient ProviderUnavailableError on the FIRST attempt must be retried (not skipped);
    the doc succeeds on the retry and is NOT in result.skipped. (Reuses is_recoverable.)"""
    import stoa.eval.corpus as corpus_mod
    from stoa.providers.errors import ProviderUnavailableError

    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "acme.md").write_text("Acme is based in Seattle. It builds widgets in Seattle.")
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json()])

    real_ingest = corpus_mod.ingest
    calls = {"n": 0}
    def _flaky_ingest(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ProviderUnavailableError("Couldn't reach bedrock")   # transient, 1st attempt
        return real_ingest(*args, **kwargs)
    monkeypatch.setattr(corpus_mod, "ingest", _flaky_ingest)

    result = corpus_mod.ingest_corpus(session=db_session, settings=settings, llm=llm,
                                      corpus_dir=str(corpus), _sleep=lambda _d: None)
    assert result.skipped == []                 # retried, not skipped
    assert calls["n"] == 2                       # one failure + one successful retry
    assert "acme.md" in result.source_id_by_label


def test_ingest_corpus_skips_after_exhausting_retries(db_session, tmp_path, monkeypatch):
    """A doc that fails transiently on EVERY attempt is skipped after max_attempts (loud, not a hang)."""
    import stoa.eval.corpus as corpus_mod
    from stoa.providers.errors import ProviderUnavailableError

    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "acme.md").write_text("Acme is based in Seattle.")
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json()])

    def _always_down(*args, **kwargs):
        raise ProviderUnavailableError("Couldn't reach bedrock")
    monkeypatch.setattr(corpus_mod, "ingest", _always_down)

    result = corpus_mod.ingest_corpus(session=db_session, settings=settings, llm=llm,
                                      corpus_dir=str(corpus), _sleep=lambda _d: None)
    assert result.skipped == ["acme.md"]


def test_ingest_corpus_does_not_retry_fatal_error(db_session, tmp_path, monkeypatch):
    """A NON-recoverable error (e.g. malformed extraction) is skipped immediately — retries would
    waste time on a genuinely broken doc. Assert ingest was called exactly once (no retry)."""
    import stoa.eval.corpus as corpus_mod
    from stoa.ingest.extract import ExtractionError

    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "bad.md").write_text("will fail")
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json()])

    calls = {"n": 0}
    def _fatal(*args, **kwargs):
        calls["n"] += 1
        raise ExtractionError("malformed")     # NOT in is_recoverable's allowlist → fatal
    monkeypatch.setattr(corpus_mod, "ingest", _fatal)

    result = corpus_mod.ingest_corpus(session=db_session, settings=settings, llm=llm,
                                      corpus_dir=str(corpus), _sleep=lambda _d: None)
    assert result.skipped == ["bad.md"]
    assert calls["n"] == 1                       # fatal → NO retry


def test_teardown_brain_removes_rows(db_session, tmp_path):
    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "a.md").write_text("Acme is based in Seattle.")
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"))
    result = ingest_corpus(session=db_session, settings=settings,
                           llm=FakeLLM(responses=[_extraction_json()] * 2),
                           corpus_dir=str(corpus), brain_name="eval-corpus")
    db_session.flush()
    teardown_brain(db_session, result.brain_id)
    db_session.flush()
    assert db_session.query(Brain).filter_by(id=result.brain_id).first() is None
    assert db_session.query(Source).filter_by(brain_id=result.brain_id).count() == 0
