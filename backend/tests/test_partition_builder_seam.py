import stoa.retrieval.pipeline as pipeline


def test_partition_builder_default_is_none():
    assert pipeline._partition_builder is None


def test_set_and_clear_partition_builder():
    sentinel = lambda session, ident, brain_ids: []
    pipeline.set_partition_builder(sentinel)
    try:
        assert pipeline._partition_builder is sentinel
    finally:
        pipeline.set_partition_builder(None)
    assert pipeline._partition_builder is None


def test_build_partitions_returns_none_when_no_builder():
    assert pipeline.build_partitions_for(session=None, ident=None, brain_ids=[]) is None


def test_build_partitions_delegates_to_installed_builder():
    calls = {}
    def builder(session, ident, brain_ids):
        calls["args"] = (session, ident, brain_ids)
        return ["PARTITION"]
    pipeline.set_partition_builder(builder)
    try:
        out = pipeline.build_partitions_for(session="S", ident="I", brain_ids=["B"])
    finally:
        pipeline.set_partition_builder(None)
    assert out == ["PARTITION"]
    assert calls["args"] == ("S", "I", ["B"])


class _RetrievalStub:
    """Minimal stand-in for a Retrieval — answer() only reads these attributes off retrieve()'s
    result on the with_gap_note=False / include_trace=False path (avoids the real schema's required
    ContextBlock and any DB)."""
    citations: list = []
    embedder_note = ""
    retrieval_note = ""
    sources: list = []


class _NoFlushSession:
    """Stand-in for a SQLAlchemy Session — answer() calls session.flush() after synthesis; no-op it."""

    def flush(self):
        return None


def test_installed_builder_partitions_reach_answer(monkeypatch):
    """End-to-end thread-through (no DB): an installed builder's partitions, built via the same
    build_partitions_for call the routes make, actually arrive at retrieve() as partitions=. Proves
    the seam is WIRED at a consumption site, not merely defined. answer() calls retrieve() internally,
    so capturing retrieve's partitions= IS the consumption-site assertion; retrieve/synthesis/record
    are stubbed and gap-note/trace are off so nothing touches a DB."""
    captured = {}

    def fake_retrieve(*, partitions=None, **kwargs):
        captured["partitions"] = partitions
        return _RetrievalStub()

    monkeypatch.setattr(pipeline, "retrieve", fake_retrieve)
    monkeypatch.setattr(pipeline, "synthesize_stream", lambda llm, r: iter([]))
    monkeypatch.setattr(pipeline, "_synthesis_llm", lambda session, llm, brain_ids, chat_model: llm)
    monkeypatch.setattr(pipeline, "record_answer", lambda **kwargs: None)

    def builder(session, ident, brain_ids):
        return ["PARTITION-A", "PARTITION-B"]

    pipeline.set_partition_builder(builder)
    try:
        parts = pipeline.build_partitions_for(session=None, ident=None, brain_ids=[])
        pipeline.answer(session=_NoFlushSession(), settings=None, llm=object(),
                        brain_ids=[], question="q", partitions=parts, with_gap_note=False)
    finally:
        pipeline.set_partition_builder(None)

    assert captured["partitions"] == ["PARTITION-A", "PARTITION-B"]
