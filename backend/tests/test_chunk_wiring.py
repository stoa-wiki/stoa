"""The chunk-sizing params (settings.chunk_*) and the brain's pinned embedder id must reach
chunk_markdown at BOTH call sites (pipeline.ingest + bundle.import_brain) so an offline rebuild
re-derives the same chunks as the original ingest. This drives the pipeline site end-to-end via
the fake LLM + a spy on chunk_markdown."""
import json

import stoa.ingest.pipeline as pipe_mod
from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.ingest.schemas import ChunkText
from stoa.providers.document import get_converter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import get_storage
from stoa.repository import create_brain


def _extraction_json():
    return json.dumps({"entities": [{"name": "Acme", "type": "org", "summary": "s"}],
                       "relationships": [],
                       "claims": [{"entity": "Acme", "text": "Acme is in Seattle"}]})


def test_pipeline_threads_chunk_params_and_model_id(db_session, tmp_path, monkeypatch):
    """pipeline.ingest passes settings.chunk_* + the brain embedder id into chunk_markdown."""
    captured = {}

    def _spy(markdown, *, target_tokens, overlap_tokens, model_id):
        captured.update(target_tokens=target_tokens, overlap_tokens=overlap_tokens,
                        model_id=model_id)
        return [ChunkText(text=markdown or "x", ordinal=0)]
    monkeypatch.setattr(pipe_mod, "chunk_markdown", _spy)

    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path / "store"),
                        chunk_target_tokens=333, chunk_overlap_tokens=42)
    brain = create_brain(db_session, name="W", embed_model_id="fake-embedding")
    db_session.flush()
    llm = FakeLLM(responses=[_extraction_json(), _extraction_json(), "answer"])
    ingest(session=db_session, settings=settings, storage=get_storage(settings),
           converter=get_converter(settings), llm=llm, brain_id=brain.id,
           filename="acme.md", raw_bytes=b"Acme is in Seattle.", context_note="",
           denoise=False, mode="auto")

    assert captured["target_tokens"] == 333
    assert captured["overlap_tokens"] == 42
    assert captured["model_id"] == "fake-embedding"   # the brain's pinned embedder


def test_importer_threads_chunk_params_and_model_id(db_session, tmp_path, monkeypatch):
    """import_brain re-chunks with settings.chunk_* + the brain embedder id — rebuild parity with
    the ingest pipeline (which test_pipeline_threads_chunk_params_and_model_id covers)."""
    import stoa.bundle.importer as importer_mod
    from stoa.bundle.export import export_full
    from stoa.bundle.importer import import_brain
    from stoa.providers.document import MarkItDownConverter
    from stoa.providers.storage import FilesystemStorage

    # Build a brain with one Source whose markdown is stored, then export a bundle — the same setup
    # the bundle-import tests use (ingest creates the Source + denoised/converted_md in storage).
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    storage = FilesystemStorage(root=str(tmp_path))
    brain = create_brain(db_session, name="B"); db_session.flush()
    ingest(session=db_session, settings=settings, storage=storage, converter=MarkItDownConverter(),
           llm=FakeLLM(responses=[_extraction_json()]), brain_id=brain.id, filename="src.txt",
           raw_bytes=b"Acme is in Seattle.", context_note="n", description="seed",
           denoise=False, mode="auto")
    db_session.flush()
    export_full(db_session, storage, brain.id, embedding_model_id="fake-embedding")

    # Spy the importer's own binding of chunk_markdown (patched AFTER ingest/export so only the
    # re-chunk loop inside import_brain is observed, not the pipeline's chunk call).
    captured = {}

    def _spy(markdown, *, target_tokens, overlap_tokens, model_id):
        captured.update(target_tokens=target_tokens, overlap_tokens=overlap_tokens,
                        model_id=model_id)
        return [ChunkText(text=markdown or "x", ordinal=0)]
    monkeypatch.setattr(importer_mod, "chunk_markdown", _spy)

    import_settings = Settings(_env_file=None, storage_fs_root=str(tmp_path),
                               chunk_target_tokens=321, chunk_overlap_tokens=21)
    import_brain(db_session, storage, FakeLLM(responses=[]), brain.id, settings=import_settings)

    assert captured["target_tokens"] == 321
    assert captured["overlap_tokens"] == 21
    assert captured["model_id"]                       # the brain's embedder id (non-empty)
    assert captured["model_id"] == "fake-embedding"
