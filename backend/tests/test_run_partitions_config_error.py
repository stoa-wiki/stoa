"""_run_partitions treats a PartitionConfigError distinctly from a transient gap.

A PartitionConfigError means a source can NEVER answer as-configured (e.g. a per-owner
partition whose owning tenant has no key to embed the query on). Unlike a timeout / transient backend
error — which is dropped to a survivor-preserving gap — a config error on the LONE partition must
RE-RAISE (fail loud), so a keyless brain never masquerades as an empty ("nothing found") brain. With
OTHER partitions present, the misconfigured one is skipped with a DISTINCT config note and the
survivors still answer.

These are pure unit tests over `_run_partitions` with fake partitions (simple objects exposing
`.retrieve(question, candidate_k=...)`), so they exercise the coordinator's exception handling with no
DB. The OSS engine never RAISES PartitionConfigError (its single INLINE partition path never enters
_run_partitions) — this only guards a multi-partition consumer.
"""
import pytest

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


def test_lone_partition_config_error_reraises():
    """A LONE keyless partition: _run_partitions re-raises PartitionConfigError (no survivor → fail
    loud) rather than returning a silent empty answer that looks like 'nothing found'."""
    p = _FakePartition(raises=PartitionConfigError("tenant B has no embedding key"))
    with pytest.raises(PartitionConfigError):
        _run_partitions([p], "q", candidate_k=10)


def test_multi_partition_config_error_survivor_answers_with_distinct_note():
    """A MULTI-partition ask where ONE partition raises PartitionConfigError: the survivor's
    contribution is returned AND a DISTINCT config note (not the generic 'unavailable' gap) appears."""
    survivor_contribution = object()
    good = _FakePartition(contribution=survivor_contribution)
    bad = _FakePartition(raises=PartitionConfigError("tenant B has no embedding key"))

    contributions, notes = _run_partitions([good, bad], "q", candidate_k=10)

    assert contributions == [survivor_contribution], "the correctly-configured survivor must still answer"
    assert any("not configured" in n for n in notes), (
        f"a distinct config note must surface the misconfigured source, got {notes}")
    assert not any("unavailable" in n for n in notes), (
        f"a config error must NOT use the generic transient 'unavailable' gap note, got {notes}")


def test_multi_partition_transient_failure_still_drops_to_generic_gap():
    """A non-config (transient) failure keeps today's behavior: dropped to the generic 'unavailable'
    gap, survivors answer — proving the config-error branch didn't change the transient path."""
    survivor_contribution = object()
    good = _FakePartition(contribution=survivor_contribution)
    flaky = _FakePartition(raises=RuntimeError("connection reset"))

    contributions, notes = _run_partitions([good, flaky], "q", candidate_k=10)

    assert contributions == [survivor_contribution]
    assert any("unavailable" in n for n in notes), (
        f"a transient failure must still drop to the generic 'unavailable' gap, got {notes}")


def test_lone_partition_transient_failure_still_drops_to_gap():
    """A LONE partition that fails TRANSIENTLY (not a config error) keeps today's behavior: dropped to a
    gap, returns no contributions (does NOT re-raise). Only PartitionConfigError re-raises when lone."""
    flaky = _FakePartition(raises=RuntimeError("connection reset"))
    contributions, notes = _run_partitions([flaky], "q", candidate_k=10)
    assert contributions == []
    assert any("unavailable" in n for n in notes)
