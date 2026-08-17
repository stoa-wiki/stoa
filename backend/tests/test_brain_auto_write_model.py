"""Per-brain auto_write write-posture flag (MCP).

Default False = agent writes go to the MCP stage for human review; True = auto-commit (owner
opt-in only). Backend data only here — the endpoint, write-wiring, and frontend are separate
tasks. This test covers the column default + the brain.json round-trip."""
from __future__ import annotations


def test_brain_auto_write_defaults_false(db_session):
    from stoa.models import Brain
    b = Brain(name="research"); db_session.add(b); db_session.flush()
    db_session.refresh(b)
    assert b.auto_write is False


def test_brain_auto_write_roundtrips_in_manifest(db_session):
    # brain.json export includes auto_write; import restores it.
    from stoa.bundle.export import _brain_manifest_fields  # small extracted helper (Step 4)
    from stoa.models import Brain
    b = Brain(name="research", auto_write=True); db_session.add(b); db_session.flush()
    fields = _brain_manifest_fields(b)
    assert fields["auto_write"] is True
