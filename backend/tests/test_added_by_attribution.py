from __future__ import annotations
import json
import uuid as _uuid


def test_source_has_nullable_added_by_id(client_db):
    """A Source can be created with no uploader (none-mode/solo) and the column is nullable."""
    from stoa.models import Source
    b = client_db.post("/brains", json={"name": "B"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="No uploader", storage_uri="file://x", status="ingested")
    s.add(src); s.flush()
    assert src.added_by_id is None
    s.commit(); s.close()


def _extraction_json() -> str:
    """A minimal EXTRACT response (mirrors test_ingest_pipeline.py's helper)."""
    return json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Engineer"},
                     {"name": "Acme", "type": "org", "summary": "Company"}],
        "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
        "claims": [{"entity": "Alice", "text": "Alice joined Acme in 2020"}],
    })


def test_ingest_stamps_added_by_id_on_the_source(db_session, tmp_path):
    """ingest(..., added_by_id=<uuid>) persists it on the Source; None leaves it null."""
    from stoa.config import Settings
    from stoa.ingest.pipeline import ingest
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.document import MarkItDownConverter
    from stoa.repository import create_brain
    from stoa.models import Source, Identity
    b = create_brain(db_session, name="Shared"); db_session.flush()
    # a real identity row to attribute to (added_by_id is a FK → identities.id)
    ident = Identity(subject="sub-1", email="alena@example.com", display_name="Alena")
    db_session.add(ident); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    result = ingest(session=db_session, settings=settings,
                    storage=FilesystemStorage(root=str(tmp_path)),
                    converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction_json()]),
                    brain_id=b.id, filename="notes.txt",
                    raw_bytes=b"Alice joined Acme in 2020.", context_note="",
                    denoise=False, mode="auto", added_by_id=ident.id)
    src = db_session.query(Source).filter_by(brain_id=b.id).one()
    assert src.added_by_id == ident.id
    assert result.source_id == src.id


def test_ingest_added_by_none_leaves_null(db_session, tmp_path):
    """A None uploader (none-mode/solo) leaves the column null — no attribution noise."""
    from stoa.config import Settings
    from stoa.ingest.pipeline import ingest
    from stoa.providers.llm import FakeLLM
    from stoa.providers.storage import FilesystemStorage
    from stoa.providers.document import MarkItDownConverter
    from stoa.repository import create_brain
    from stoa.models import Source
    b = create_brain(db_session, name="Solo"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    ingest(session=db_session, settings=settings, storage=FilesystemStorage(root=str(tmp_path)),
           converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction_json()]),
           brain_id=b.id, filename="n.txt", raw_bytes=b"Alice joined Acme.", context_note="",
           denoise=False, mode="auto", added_by_id=None)
    src = db_session.query(Source).filter_by(brain_id=b.id).one()
    assert src.added_by_id is None
