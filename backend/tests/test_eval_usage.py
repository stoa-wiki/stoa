import math

import pytest

from stoa.eval.usage import (UsageRecord, UsageTotals, usage_capture, record_usage,
                             active_meter, estimate_cost_usd)


def test_record_usage_is_noop_when_inactive():
    # No active capture → record_usage must be a harmless no-op (the hot chat path pays nothing).
    record_usage(UsageRecord(task="chat", input_tokens=10, output_tokens=5))
    assert active_meter() is None


def test_usage_capture_accumulates_records():
    with usage_capture() as meter:
        record_usage(UsageRecord(task="describe", input_tokens=100, output_tokens=20))
        record_usage(UsageRecord(task="extract", input_tokens=300, output_tokens=80))
    totals = meter.totals()
    assert isinstance(totals, UsageTotals)
    assert totals.input_tokens == 400
    assert totals.output_tokens == 100
    assert totals.calls == 2
    assert totals.by_task["describe"].calls == 1
    assert totals.by_task["extract"].input_tokens == 300


def test_nested_capture_restores_previous_meter():
    with usage_capture() as outer:
        record_usage(UsageRecord(task="a", input_tokens=1, output_tokens=1))
        with usage_capture() as inner:
            record_usage(UsageRecord(task="b", input_tokens=2, output_tokens=2))
        # inner records do NOT leak to outer; outer is restored as active
        assert inner.totals().calls == 1
        assert active_meter() is outer
        record_usage(UsageRecord(task="c", input_tokens=3, output_tokens=3))
    assert outer.totals().calls == 2  # 'a' and 'c', not 'b'


def test_capture_restores_meter_even_on_exception():
    # The try/finally restore must hold even when the with-block raises — locks the guarantee
    # against a future refactor that drops the finally.
    assert active_meter() is None
    with pytest.raises(ValueError):
        with usage_capture():
            record_usage(UsageRecord(task="x", input_tokens=1))
            raise ValueError("boom")
    assert active_meter() is None  # finally restored it


def test_estimate_cost_usd_from_price_map():
    # Bedrock Opus 4.8 = $5/M input, $25/M output. 1M in + 1M out = $30.
    totals = UsageTotals(input_tokens=1_000_000, output_tokens=1_000_000, calls=1)
    usd = estimate_cost_usd(totals, input_per_mtok=5.0, output_per_mtok=25.0)
    assert math.isclose(usd, 30.0, rel_tol=1e-6)
