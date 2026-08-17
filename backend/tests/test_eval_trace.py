import json
import uuid

from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.providers.document import MarkItDownConverter
from stoa.repository import create_brain
from stoa.retrieval.pipeline import _build_trace, retrieve
from stoa.retrieval.schemas import GraphContextNode, SeedHit


def _extraction_json():
    return json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Engineer at Acme"}],
        "relationships": [],
        "claims": [{"entity": "Alice", "text": "Alice joined Acme in 2020"}],
    })


def test_retrieve_attaches_trace_with_seed_and_context_sources(db_session, tmp_path):
    b = create_brain(db_session, name="Work"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    ingest(session=db_session, settings=settings, storage=FilesystemStorage(root=str(tmp_path)),
           converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction_json()]),
           brain_id=b.id, filename="notes.txt",
           raw_bytes=b"Alice joined Acme in 2020. She works at Acme.",
           context_note="company notes", denoise=False, mode="auto")
    db_session.flush()

    r = retrieve(session=db_session, settings=settings,
                 llm=FakeLLM(responses=["unused"]), brain_ids=[b.id],
                 question="When did Alice join Acme?")

    assert r.trace is not None
    # seed_source_ids is the ranked (best-first) list of source ids behind the seed chunks
    assert isinstance(r.trace.seed_source_ids, list)
    # context_source_ids is what reached the assembled context (seeds + graph claim provenance)
    assert isinstance(r.trace.context_source_ids, list)
    # the ingested source must appear (there is exactly one source here)
    from stoa.models import Source
    src_id = str(db_session.query(Source).filter_by(brain_id=b.id).one().id)
    assert src_id in r.trace.seed_source_ids
    assert src_id in r.trace.context_source_ids


def test_retrieve_trace_well_formed_when_no_graph_hit(db_session, tmp_path):
    b = create_brain(db_session, name="Work2"); db_session.flush()
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    ingest(session=db_session, settings=settings, storage=FilesystemStorage(root=str(tmp_path)),
           converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction_json()]),
           brain_id=b.id, filename="notes.txt",
           raw_bytes=b"Alice joined Acme in 2020. She works at Acme.",
           context_note="company notes", denoise=False, mode="auto")
    db_session.flush()
    # a query whose terms don't match any node name → seed→node linking yields nothing
    r = retrieve(session=db_session, settings=settings,
                 llm=FakeLLM(responses=["unused"]), brain_ids=[b.id],
                 question="zzz totally unrelated xyzzy query")
    assert r.trace is not None
    assert isinstance(r.trace.seed_source_ids, list)
    assert isinstance(r.trace.context_source_ids, list)
    # no raise, well-formed even if empty


class _FakeChunkSession:
    """Minimal stand-in for the only DB read `_build_trace` makes: `session.execute(select(...))`
    over Chunk.id/Chunk.source_id, yielding (chunk_id, source_id) tuples. We control the mapping so
    the test is pure (no DB, no ingest) and targets the ordering contract directly."""

    def __init__(self, src_by_chunk: dict[uuid.UUID, uuid.UUID]):
        self._src_by_chunk = src_by_chunk

    def execute(self, _stmt):
        return list(self._src_by_chunk.items())


def test_context_source_ids_are_rank_ordered_seeds_first_not_alphabetical():
    """Freeze-run finding: context_source_ids must be rank-ordered (seed sources first, in seed
    rank order, then graph-walk sources) — NOT alphabetical. Otherwise recall_at_k truncates the gold
    source out of an arbitrary alphabetical top-k window, making context_recall < seed_recall (which
    is logically impossible: context ⊇ seed)."""
    # Two seed sources whose RANK order is [late-sorting, early-sorting] — i.e. the rank-1 source
    # sorts LAST alphabetically. A graph-walk-only source is added that sorts FIRST alphabetically.
    # Under the old sorted() code: context_source_ids would lead with the alphabetically-first ids
    # (the graph-only "aaa-src" and the rank-2 seed), pushing the rank-1 seed out of a top-1 window.
    src_rank1 = uuid.UUID("ffffffff-ffff-ffff-ffff-ffffffffffff")  # sorts LAST  — but is rank-1
    src_rank2 = uuid.UUID("11111111-1111-1111-1111-111111111111")  # sorts early — rank-2 seed
    src_graph = uuid.UUID("00000000-0000-0000-0000-000000000001")  # sorts FIRST — graph-walk only
    chunk_rank1 = uuid.uuid4()
    chunk_rank2 = uuid.uuid4()
    brain_id = str(uuid.uuid4())

    # seeds in retrieval-rank order (best-first): rank-1 source first, then rank-2 source
    seeds = [
        SeedHit(kind="chunk", ref_id=str(chunk_rank1), brain_id=brain_id,
                text="rank-1 chunk", score=0.1, source_title="Zztop Doc"),
        SeedHit(kind="chunk", ref_id=str(chunk_rank2), brain_id=brain_id,
                text="rank-2 chunk", score=0.2, source_title="Aaa Doc"),
    ]
    graph_nodes = [
        GraphContextNode(node_id=str(uuid.uuid4()), brain_id=brain_id, name="Node",
                         source_ids=[str(src_graph)]),
    ]
    session = _FakeChunkSession({chunk_rank1: src_rank1, chunk_rank2: src_rank2})

    trace = _build_trace(session, seeds, graph_nodes, depth=1)

    # 1) seeds lead, in rank order — so a top-1 context window still contains the rank-1 seed source.
    assert trace.context_source_ids[:len(trace.seed_source_ids)] == trace.seed_source_ids
    assert trace.seed_source_ids == [str(src_rank1), str(src_rank2)]
    # 2) every seed source is present (context is a superset of seed)
    assert set(trace.seed_source_ids) <= set(trace.context_source_ids)
    # 3) the graph-walk-only source appears AFTER the seeds (recall potential, deduped, appended)
    assert trace.context_source_ids == [str(src_rank1), str(src_rank2), str(src_graph)]
