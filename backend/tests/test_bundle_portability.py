import shutil

from stoa.bundle.export import export_full
from stoa.bundle.importer import import_brain
from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.models import Brain, Source
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain


def test_bundle_moves_across_storage_roots(db_session, tmp_path):
    import json
    root_a = tmp_path / "a"
    root_b = tmp_path / "b"
    settings = Settings(_env_file=None, storage_fs_root=str(root_a))
    storage_a = FilesystemStorage(root=str(root_a))
    b = create_brain(db_session, name="B"); db_session.flush()
    payload = json.dumps({"entities": [{"name": "Alice", "type": "person", "summary": ""}],
                          "relationships": [], "claims": [{"entity": "Alice", "text": "fact"}]})
    ingest(session=db_session, settings=settings, storage=storage_a, converter=MarkItDownConverter(),
           llm=FakeLLM(responses=[payload]), brain_id=b.id, filename="s.txt",
           raw_bytes=b"Alice fact.", context_note="n", description="d", denoise=False, mode="auto")
    db_session.flush()
    export_full(db_session, storage_a, b.id, embedding_model_id="fake-embedding")

    # move the whole bundle tree from root A to root B, wipe the DB, import under root B
    shutil.copytree(root_a / "brains", root_b / "brains")
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, FilesystemStorage(root=str(root_b)), FakeLLM(responses=[]), b.id)
    db_session.flush()

    # sources' storage_uri now resolves under root B (bare keys were portable, not absolute paths)
    src = db_session.query(Source).filter_by(brain_id=b.id).first()
    assert src is not None and src.storage_uri.startswith("file://brains/")
    assert FilesystemStorage(root=str(root_b)).exists(src.storage_uri[len("file://"):])
