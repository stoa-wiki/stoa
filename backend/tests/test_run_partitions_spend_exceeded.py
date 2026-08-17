"""Final swallow layer: _run_partitions RE-RAISES SpendExceeded — never a per-source gap note.

The hosted reranker is routed through the spend-gate (a hard budget cap → `SpendExceeded` → HTTP
402). `_safe_rerank` already re-raises it, but `_safe_rerank` runs INSIDE a partition's `retrieve()`,
and the hosted path (the ONLY place a spend-gate is ever installed) ALWAYS fans out through
`_run_partitions` — whose broad `except Exception` would RE-SWALLOW the propagated `SpendExceeded`
into a "a knowledge source was unavailable and was skipped" gap note, so the 402 would never surface.

The product decision (mirrors the `PartitionConfigError` special-case + the synthesis-path precedent
`chat.py` surfacing SpendExceeded before its broad catch): a spend cap ALWAYS re-raises from
`_run_partitions` — for BOTH the lone-partition AND the multi-partition fan-out. A cap is not a
dead/slow source (unlike a timeout or a partition bug): it means the ACCOUNT's hard budget is
exhausted. Degrading it to a "source skipped" gap note would silently return a partial answer while
hiding that the user hit a money limit. Unlike `PartitionConfigError` (per-source → degrades when
OTHER partitions can still answer), a cap is account-WIDE, so it always fails the whole ask loud → 402.

Pure unit tests over `_run_partitions` with fake partitions (simple objects exposing
`.retrieve(question, candidate_k=...)`) — same style as test_run_partitions_config_error.py.
"""
import pytest

from stoa.api.spend import SpendExceeded
from stoa.retrieval.pipeline import PartitionConfigError, _run_partitions


class _FakePartition:
    """A minimal RetrievalPartition stand-in: exposes retrieve(question, candidate_k=...). Either
    returns a canned contribution or raises a supplied exception."""

    def __init__(self, *, contribution=None, raises: Exception | None = None):
        self._contribution = contribution
        self._raises = raises
        self.calls: list[tuple[str, int | None]] = []

    def retrieve(self, question, *, candidate_k=None):
        self.calls.append((question, candidate_k))
        if self._raises is not None:
            raise self._raises
        return self._contribution


def test_run_partitions_reraises_spend_exceeded_lone_partition():
    """A LONE partition whose reranker hit the account's hard cap: _run_partitions RE-RAISES
    SpendExceeded (→ the clean 402) rather than returning a silent gap note."""
    p = _FakePartition(raises=SpendExceeded("rerank cap reached"))
    with pytest.raises(SpendExceeded):
        _run_partitions([p], "q", candidate_k=10)


def test_run_partitions_reraises_spend_exceeded_multi_partition():
    """THE key product-decision test: a MULTI-partition ask where ONE partition raises SpendExceeded
    and the other WOULD succeed. A cap is ACCOUNT-WIDE (not a skippable per-source failure), so the
    whole ask must RAISE SpendExceeded → 402 — it must NOT degrade to a partial answer + gap note."""
    survivor_contribution = object()
    good = _FakePartition(contribution=survivor_contribution)
    capped = _FakePartition(raises=SpendExceeded("rerank cap reached"))

    with pytest.raises(SpendExceeded):
        _run_partitions([good, capped], "q", candidate_k=10)


def test_run_partitions_still_degrades_genuine_partition_failure():
    """Regression guard: a GENUINE (transient) partition failure still keeps the resiliency behavior —
    dropped to a generic 'unavailable' gap and the survivors answer — and PartitionConfigError behavior
    is unchanged (lone → re-raise, multi → distinct config note). Only SpendExceeded is the new
    account-wide re-raise; the propagate-cap change must not break the fail-open resiliency path."""
    # (a) transient RuntimeError → generic gap, survivors answer.
    survivor_contribution = object()
    good = _FakePartition(contribution=survivor_contribution)
    flaky = _FakePartition(raises=RuntimeError("connection reset"))
    contributions, notes = _run_partitions([good, flaky], "q", candidate_k=10)
    assert contributions == [survivor_contribution], "the healthy survivor must still answer"
    assert any("unavailable" in n for n in notes), (
        f"a transient failure must still drop to the generic 'unavailable' gap, got {notes}")

    # (b) PartitionConfigError unchanged — LONE re-raises (no survivor to fall back to).
    lone_bad = _FakePartition(raises=PartitionConfigError("tenant B has no embedding key"))
    with pytest.raises(PartitionConfigError):
        _run_partitions([lone_bad], "q", candidate_k=10)

    # (c) PartitionConfigError unchanged — MULTI degrades to a distinct config note, survivors answer.
    good2 = _FakePartition(contribution=survivor_contribution)
    misconfigured = _FakePartition(raises=PartitionConfigError("tenant B has no embedding key"))
    contributions2, notes2 = _run_partitions([good2, misconfigured], "q", candidate_k=10)
    assert contributions2 == [survivor_contribution]
    assert any("not configured" in n for n in notes2), (
        f"a config error must still surface a distinct config note, got {notes2}")
