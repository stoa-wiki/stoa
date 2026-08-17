"""The inert pre-ingest gate seam: default = no gate (self-host byte-identical); an installed gate
may raise IngestBlocked to refuse NEW ingest at a cap. Mirrors stoa.api.spend.set_spend_gate."""
import uuid

import pytest

from stoa.api import ingest_gate


@pytest.fixture(autouse=True)
def _clear():
    ingest_gate.set_ingest_gate(None)
    yield
    ingest_gate.set_ingest_gate(None)


def test_default_no_gate_allows():
    # No installed gate → check_ingest is a no-op (returns None, never raises).
    ingest_gate.check_ingest(ingest_gate.IngestGateContext(brain_id=uuid.uuid4(), incoming_bytes=10))


def test_installed_gate_can_block():
    def _gate(ctx):
        raise ingest_gate.IngestBlocked("full")
    ingest_gate.set_ingest_gate(_gate)
    with pytest.raises(ingest_gate.IngestBlocked):
        ingest_gate.check_ingest(ingest_gate.IngestGateContext(brain_id=uuid.uuid4(), incoming_bytes=10))


def test_get_ingest_gate_reflects_install_and_clear():
    assert ingest_gate.get_ingest_gate() is None
    g = lambda ctx: None  # noqa: E731
    ingest_gate.set_ingest_gate(g)
    assert ingest_gate.get_ingest_gate() is g
    ingest_gate.set_ingest_gate(None)
    assert ingest_gate.get_ingest_gate() is None
