import json
from pathlib import Path
from stoa.config import Settings
from stoa.providers.llm import FakeLLM
from stoa.eval.corpus import ingest_corpus, teardown_brain
from stoa.eval.fingerprint import compute_ingest_fingerprint


def _settings():
    return Settings(_env_file=None, llm_provider="fake")


def _extraction_json():
    return json.dumps({
        "entities": [{"name": "Acme", "type": "org", "summary": "A company"}],
        "relationships": [],
        "claims": [{"entity": "Acme", "text": "Acme is based in Seattle"}],
    })


def test_ingest_corpus_skips_underscore_and_dot_files(db_session, tmp_path):
    corpus = tmp_path / "corpus"; corpus.mkdir()
    (corpus / "real-doc.md").write_text("Acme is based in Seattle and builds widgets.")
    (corpus / "_BRIDGES.md").write_text("PLANNING NOTE: leaks every answer; must NOT be ingested.")
    (corpus / ".notes.md").write_text("dotfile note, also skipped")
    # Valid extraction JSON so the one real doc ingests; if the _/. notes were NOT skipped they'd
    # also be ingested (and the assertion below would catch the leak).
    res = ingest_corpus(session=db_session, settings=_settings(),
                        llm=FakeLLM(responses=[_extraction_json()] * 3),
                        corpus_dir=str(corpus), brain_name="eval-skip-test")
    titles = set(res.source_id_by_label.keys())
    assert titles == {"real-doc.md"}, f"only the real doc should ingest, got {titles}"
    teardown_brain(db_session, res.brain_id)


def test_fingerprint_ignores_underscore_files(tmp_path):
    corpus = tmp_path / "c"; corpus.mkdir()
    (corpus / "real.md").write_text("Aurora is the system of record for Orion.")
    common = dict(llm_provider="bedrock", describe_model_id="d", extract_model_id="e",
                  reconcile_model_id="r", embed_model_id="m")
    before = compute_ingest_fingerprint(str(corpus), **common).digest
    # adding a planning NOTE must NOT change the fingerprint (it's not corpus data)
    (corpus / "_BRIDGES.md").write_text("a planning note with different bytes entirely")
    after = compute_ingest_fingerprint(str(corpus), **common).digest
    assert before == after, "a non-corpus _-note must not affect the ingest fingerprint"
