"""Always-on pluggable usage sink. record_usage() ALWAYS routes to a module-level sink
when one is set (an optional usage ledger), INDEPENDENT of whether an eval meter is active.
Default (no sink) stays byte-identical to before: a no-op when no eval capture is active. The
existing eval usage_capture() meter behavior is unchanged and continues to work alongside a sink."""
import logging

import pytest

from stoa.eval.usage import (UsageRecord, record_usage, set_usage_sink, usage_capture)


@pytest.fixture(autouse=True)
def _reset_sink():
    # A leaked sink would corrupt every later test — always clear it, even if the test raises.
    try:
        yield
    finally:
        set_usage_sink(None)


def test_sink_receives_every_record_when_set():
    seen: list[UsageRecord] = []
    set_usage_sink(seen.append)
    rec = UsageRecord(task="chat", input_tokens=42, output_tokens=7)
    record_usage(rec)
    assert seen == [rec]


def test_default_no_sink_is_a_noop_and_does_not_error():
    # No sink, no active capture → record_usage is a harmless no-op (byte-identical to before the sink).
    record_usage(UsageRecord(task="chat", input_tokens=10, output_tokens=5))  # must not raise


def test_eval_capture_meter_still_works_with_no_sink():
    # The existing eval-meter path is untouched: a record inside a capture still lands in the meter.
    with usage_capture() as meter:
        record_usage(UsageRecord(task="extract", input_tokens=300, output_tokens=80))
    t = meter.totals()
    assert t.input_tokens == 300
    assert t.output_tokens == 80
    assert t.by_task["extract"].calls == 1


def test_sink_and_active_meter_both_receive_the_record():
    # Sink is INDEPENDENT of the meter: with both active, the record reaches BOTH.
    seen: list[UsageRecord] = []
    set_usage_sink(seen.append)
    rec = UsageRecord(task="describe", input_tokens=100, output_tokens=20)
    with usage_capture() as meter:
        record_usage(rec)
    assert seen == [rec]                       # sink saw it
    assert meter.totals().input_tokens == 100  # meter saw it too


def test_set_usage_sink_none_restores_the_noop():
    seen: list[UsageRecord] = []
    set_usage_sink(seen.append)
    set_usage_sink(None)
    record_usage(UsageRecord(task="chat", input_tokens=1))
    assert seen == []  # cleared sink no longer receives records


def test_raising_sink_is_swallowed_but_LOGGED(caplog):
    # Fail-open is correct (a metering error must never break the LLM call) — but this is a BILLING
    # sink, so a persistently-throwing ledger must be DETECTABLE, not silent (repo "no silent
    # failures" rule). record_usage swallows the exception AND logs a warning at the boundary.
    # NOTE: a prior in-process `alembic upgrade` test runs fileConfig() with the default
    # disable_existing_loggers=True, which flips this module logger's `.disabled` flag for the rest
    # of the session (test-suite artifact only — prod runs migrations in a subprocess, see
    # entrypoint.py). caplog.at_level does NOT reset `.disabled`, so re-enable it explicitly.
    logging.getLogger("stoa.eval.usage").disabled = False
    def _boom(_rec):
        raise RuntimeError("ledger down")
    set_usage_sink(_boom)
    with caplog.at_level(logging.WARNING, logger="stoa.eval.usage"):
        record_usage(UsageRecord(task="chat", input_tokens=9, output_tokens=1))  # must NOT raise
    assert any(r.levelno == logging.WARNING for r in caplog.records)
    assert any("sink" in r.getMessage().lower() for r in caplog.records)
    # exc_info is attached so the operator sees WHY the ledger dropped the record.
    assert any(r.exc_info is not None for r in caplog.records)


def test_working_sink_does_not_log(caplog):
    # The happy path stays quiet — no warning spam when the ledger is healthy.
    logging.getLogger("stoa.eval.usage").disabled = False  # see the disable_existing_loggers note above
    seen = []
    set_usage_sink(seen.append)
    with caplog.at_level(logging.WARNING, logger="stoa.eval.usage"):
        record_usage(UsageRecord(task="chat", input_tokens=1))
    assert seen and not any(r.levelno >= logging.WARNING for r in caplog.records)
