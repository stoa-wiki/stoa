"""The engine's DEFAULT LOCAL usage sink.

So a free self-hoster records token usage into the SAME `usage_events` a paid managed tenant does (ONE
metering foundation). Unlike the managed tenant-attributed sink (which arms a tenant scope + DROPS a
None-tenant row), the local sink writes `tenant_id=None` directly — that inert-tenant row IS the OSS
usage (single-TENANT, no RLS). FAIL-OPEN (never breaks the answer). Installed GUARDED by create_app so
managed's own sink — installed BEFORE create_app runs — always wins.
"""
import pytest
from sqlalchemy.orm import Session, sessionmaker

from stoa.eval.usage import UsageRecord, get_sink, set_usage_sink, usage_listening
from stoa.usage_models import UsageEvent
from stoa.usage_sink import install_default_usage_sink, make_local_usage_sink


@pytest.fixture(autouse=True)
def _reset_sink():
    # This file installs sinks; a leaked global would corrupt later tests. Reset before AND after.
    set_usage_sink(None)
    try:
        yield
    finally:
        set_usage_sink(None)


def _factory_for(db_session) -> "sessionmaker[Session]":
    return sessionmaker(bind=db_session.get_bind(), class_=Session, expire_on_commit=False)


def test_local_sink_persists_a_usage_event_with_tenant_none(db_session):
    sink = make_local_usage_sink(_factory_for(db_session))
    sink(UsageRecord(task="chat", input_tokens=1500, output_tokens=400, model_id="openai/gpt-4o"))
    rows = db_session.query(UsageEvent).all()
    assert len(rows) == 1
    r = rows[0]
    assert r.tenant_id is None            # NEVER dropped — a None-tenant row IS the OSS usage
    assert r.task == "chat" and r.units == 1
    assert r.input_tokens == 1500 and r.output_tokens == 400
    assert r.model_id == "openai/gpt-4o"


def test_local_sink_keeps_a_none_tenant_rerank_row(db_session):
    # The MANAGED sink drops a None-tenant row; the OSS local sink KEEPS it (units = doc-count).
    make_local_usage_sink(_factory_for(db_session))(UsageRecord(task="rerank", input_tokens=5))
    rows = db_session.query(UsageEvent).all()
    assert len(rows) == 1 and rows[0].units == 5


def test_local_sink_is_fail_open_on_a_broken_factory():
    def _broken():
        raise RuntimeError("db down")
    # A broken factory must NOT raise — the meter never breaks the metered call.
    make_local_usage_sink(_broken)(UsageRecord(task="chat", input_tokens=1))


def test_install_default_sets_the_sink_and_usage_listening_true():
    assert get_sink() is None
    install_default_usage_sink(sessionmaker())   # factory never invoked here (no record routed)
    assert usage_listening() is True
    assert get_sink() is not None


def test_install_default_is_a_noop_when_a_sink_already_exists():
    # Managed installs its sink BEFORE create_app → the engine default must NOT clobber it.
    def _managed_sink(_rec):
        return None
    set_usage_sink(_managed_sink)
    install_default_usage_sink(sessionmaker())
    assert get_sink() is _managed_sink            # managed's sink WON regardless of call order


def test_install_default_is_a_noop_when_factory_is_none():
    install_default_usage_sink(None)
    assert get_sink() is None                      # nothing to record without a DB — inert
