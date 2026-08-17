import json

from stoa.config import Settings
from stoa.retrieval.pipeline import answer
from stoa.ingest.pipeline import ingest
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.providers.document import MarkItDownConverter
from stoa.repository import create_brain
from stoa.models import Page


def test_retrieve_returns_prompt_and_citations_without_mutating(db_session):
    from stoa.providers.llm import FakeLLM
    from stoa.retrieval.pipeline import retrieve
    from stoa.models import Event
    from stoa.repository import create_brain

    brain = create_brain(db_session, name="B"); db_session.flush()
    before = db_session.query(Event).count()

    r = retrieve(session=db_session, settings=Settings(_env_file=None),
                 llm=FakeLLM(responses=["unused"]), brain_ids=[brain.id], question="hello?")

    assert "hello?" in r.prompt                     # question threaded into the prompt
    assert isinstance(r.citations, list)
    assert db_session.query(Event).count() == before  # retrieve() is pure reads


def test_record_answer_logs_query_always(db_session):
    from stoa.providers.llm import FakeLLM
    from stoa.retrieval.pipeline import record_answer
    from stoa.models import Event, Page
    from stoa.repository import create_brain

    brain = create_brain(db_session, name="B"); db_session.flush()

    record_answer(session=db_session, brain_ids=[brain.id], question="q?",
                  text="some answer", file_back=False, file_back_title="", llm=FakeLLM(responses=[]))
    db_session.flush()

    events = db_session.query(Event).filter_by(brain_id=brain.id, kind="query").all()
    assert len(events) == 1
    assert db_session.query(Page).filter_by(brain_id=brain.id).count() == 0  # no file-back


def test_record_answer_stamps_actor_id(db_session):
    # The query Event must carry WHO asked (attribution on a shared brain).
    import uuid
    from stoa.providers.llm import FakeLLM
    from stoa.retrieval.pipeline import record_answer
    from stoa.models import Event
    from stoa.repository import create_brain

    brain = create_brain(db_session, name="B"); db_session.flush()
    actor = uuid.uuid4()

    record_answer(session=db_session, brain_ids=[brain.id], question="q?", text="",
                  file_back=False, file_back_title="", llm=FakeLLM(responses=[]), actor_id=actor)
    db_session.flush()

    ev = db_session.query(Event).filter_by(brain_id=brain.id, kind="query").one()
    assert ev.actor_id == actor


def test_record_answer_defaults_actor_none(db_session):
    # none-mode (no real actor) — omitting actor_id must not crash and leaves it NULL.
    from stoa.providers.llm import FakeLLM
    from stoa.retrieval.pipeline import record_answer
    from stoa.models import Event
    from stoa.repository import create_brain

    brain = create_brain(db_session, name="B"); db_session.flush()

    record_answer(session=db_session, brain_ids=[brain.id], question="q?", text="",
                  file_back=False, file_back_title="", llm=FakeLLM(responses=[]))
    db_session.flush()

    ev = db_session.query(Event).filter_by(brain_id=brain.id, kind="query").one()
    assert ev.actor_id is None


def test_record_answer_sanitizes_control_chars(db_session):
    # Strip control chars (CR/LF/NUL/TAB) from the logged question so it can't forge extra
    # log lines. Still prefixed "Q: "; normal text survives.
    from stoa.providers.llm import FakeLLM
    from stoa.retrieval.pipeline import record_answer
    from stoa.models import Event
    from stoa.repository import create_brain

    brain = create_brain(db_session, name="B"); db_session.flush()

    record_answer(session=db_session, brain_ids=[brain.id],
                  question="line1\r\nFAKE: injected\x00\ttail", text="",
                  file_back=False, file_back_title="", llm=FakeLLM(responses=[]))
    db_session.flush()

    ev = db_session.query(Event).filter_by(brain_id=brain.id, kind="query").one()
    assert ev.summary.startswith("Q: ")
    for bad in ("\r", "\n", "\x00", "\t"):
        assert bad not in ev.summary
    # real text is preserved (control chars merely removed, tokens concatenated)
    assert "line1" in ev.summary and "FAKE: injected" in ev.summary and "tail" in ev.summary


def test_record_answer_files_back_when_requested(db_session):
    from stoa.providers.llm import FakeLLM
    from stoa.retrieval.pipeline import record_answer
    from stoa.models import Event, Page
    from stoa.repository import create_brain

    brain = create_brain(db_session, name="B"); db_session.flush()

    record_answer(session=db_session, brain_ids=[brain.id], question="q?",
                  text="full answer", file_back=True, file_back_title="My Title",
                  llm=FakeLLM(responses=[]))
    db_session.flush()

    pages = db_session.query(Page).filter_by(brain_id=brain.id, kind="answer").all()
    assert len(pages) == 1
    assert "full answer" in pages[0].body
    assert db_session.query(Event).filter_by(brain_id=brain.id, kind="fileback").count() == 1


def test_record_answer_skips_fileback_when_text_empty(db_session):
    from stoa.providers.llm import FakeLLM
    from stoa.retrieval.pipeline import record_answer
    from stoa.models import Page
    from stoa.repository import create_brain

    brain = create_brain(db_session, name="B"); db_session.flush()

    record_answer(session=db_session, brain_ids=[brain.id], question="q?",
                  text="", file_back=True, file_back_title="T", llm=FakeLLM(responses=[]))
    db_session.flush()
    assert db_session.query(Page).filter_by(brain_id=brain.id).count() == 0


def _extraction_json():
    return json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Engineer"},
                     {"name": "Acme", "type": "org", "summary": "Company"}],
        "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
        "claims": [{"entity": "Alice", "text": "Alice joined Acme in 2020"}],
    })


def test_answer_end_to_end(db_session, tmp_path):
    b = create_brain(db_session, name="Work"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    # ingest first (extraction JSON scripted)
    ingest(session=db_session, settings=settings, storage=FilesystemStorage(root=str(tmp_path)),
           converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction_json()]),
           brain_id=b.id, filename="notes.txt",
           raw_bytes=b"Alice joined Acme in 2020. She works at Acme.",
           context_note="company notes", denoise=False, mode="auto")
    db_session.flush()

    # now ask — the FakeLLM's next scripted response is the answer text
    ans = answer(session=db_session, settings=settings,
                 llm=FakeLLM(responses=["Alice joined Acme in 2020 [1]."]),
                 brain_ids=[b.id], question="When did Alice join Acme?")
    assert "2020" in ans.text
    assert len(ans.citations) >= 1


def test_answer_file_back_creates_page(db_session, tmp_path):
    b = create_brain(db_session, name="Work"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    ingest(session=db_session, settings=settings, storage=FilesystemStorage(root=str(tmp_path)),
           converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction_json()]),
           brain_id=b.id, filename="notes.txt",
           raw_bytes=b"Alice joined Acme in 2020.", context_note="notes",
           denoise=False, mode="auto")
    db_session.flush()
    before = db_session.query(Page).filter_by(brain_id=b.id).count()

    answer(session=db_session, settings=settings,
           llm=FakeLLM(responses=["Synthesized answer [1]."]),
           brain_ids=[b.id], question="summary?", file_back=True,
           file_back_title="Summary of Alice")
    db_session.flush()
    after = db_session.query(Page).filter_by(brain_id=b.id).count()
    assert after == before + 1


def test_retrieve_citations_carry_brain_id_and_name(db_session):
    from stoa.providers.llm import FakeLLM
    from stoa.retrieval.pipeline import retrieve
    from stoa.repository import create_brain
    from stoa.models import Source, Chunk

    llm = FakeLLM(responses=["unused"])
    brain = create_brain(db_session, name="Work"); db_session.flush()
    src = Source(brain_id=brain.id, title="notes.txt", storage_uri="file://x")
    db_session.add(src); db_session.flush()
    fact = "Alice joined Acme in 2020"
    db_session.add(Chunk(brain_id=brain.id, source_id=src.id, text=fact, ordinal=0,
                         embedding=llm.embed(fact)))
    db_session.flush()

    r = retrieve(session=db_session, settings=Settings(_env_file=None),
                 llm=llm, brain_ids=[brain.id], question=fact)

    assert r.citations, "expected at least one citation from the seeded chunk"
    assert all(c.brain_id == str(brain.id) for c in r.citations)
    assert all(c.brain_name == brain.name for c in r.citations)
