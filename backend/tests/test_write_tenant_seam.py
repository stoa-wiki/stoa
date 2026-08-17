import stoa.retrieval.pipeline as pipeline


def test_write_tenant_resolver_default_none():
    assert pipeline._write_tenant_resolver is None


def test_set_and_clear_write_tenant_resolver():
    sentinel = lambda session, brain_ids: None
    pipeline.set_write_tenant_resolver(sentinel)
    try:
        assert pipeline._write_tenant_resolver is sentinel
    finally:
        pipeline.set_write_tenant_resolver(None)
    assert pipeline._write_tenant_resolver is None


def test_resolve_write_tenant_none_when_no_resolver():
    assert pipeline.resolve_write_tenant(session=None, brain_ids=[]) is None


def test_resolve_write_tenant_delegates():
    import uuid
    tid = uuid.uuid4()
    def r(session, brain_ids):
        return tid
    pipeline.set_write_tenant_resolver(r)
    try:
        assert pipeline.resolve_write_tenant(session="S", brain_ids=["B"]) == tid
    finally:
        pipeline.set_write_tenant_resolver(None)
