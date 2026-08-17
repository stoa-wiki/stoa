import json
import uuid

import pytest

from stoa.eval.persist import lookup_brain, record_brain, forget_brain, all_entries
from stoa.repository import create_brain


def test_lookup_missing_fingerprint_returns_none(tmp_path):
    # No session needed when the fingerprint isn't in the manifest at all.
    assert lookup_brain(None, str(tmp_path), "deadbeef") is None


def test_record_then_lookup_roundtrips(tmp_path, db_session):
    b = create_brain(db_session, name="eval", embed_model_id="fake-embedding")
    db_session.flush()
    record_brain(str(tmp_path), "fp123", b.id, {"corpus": "x"})
    assert lookup_brain(db_session, str(tmp_path), "fp123") == b.id


def test_lookup_dangling_brain_id_returns_none_and_prunes(tmp_path, db_session):
    ghost = uuid.uuid4()  # never inserted → not in the DB
    record_brain(str(tmp_path), "fp404", ghost, {})
    assert lookup_brain(db_session, str(tmp_path), "fp404") is None
    # pruned: a second lookup still misses and the manifest no longer holds the dangling entry
    manifest = json.loads((tmp_path / "brains.json").read_text())
    assert "fp404" not in manifest


def test_corrupt_manifest_is_treated_as_miss(tmp_path, db_session):
    (tmp_path / "brains.json").write_text("{ this is not json")
    assert lookup_brain(db_session, str(tmp_path), "whatever") is None


def test_forget_brain_removes_entry(tmp_path, db_session):
    b = create_brain(db_session, name="eval", embed_model_id="fake-embedding")
    db_session.flush()
    record_brain(str(tmp_path), "fpX", b.id, {})
    forget_brain(str(tmp_path), "fpX")
    assert lookup_brain(db_session, str(tmp_path), "fpX") is None


def test_session_none_with_present_entry_does_not_prune(tmp_path, db_session):
    """session=None can't verify, so it returns None — but must NOT prune a present entry
    (don't destroy state we couldn't check). A later lookup WITH a session still finds it."""
    b = create_brain(db_session, name="eval", embed_model_id="fake-embedding")
    db_session.flush()
    record_brain(str(tmp_path), "fpkeep", b.id, {})
    assert lookup_brain(None, str(tmp_path), "fpkeep") is None          # unverifiable → miss
    manifest = json.loads((tmp_path / "brains.json").read_text())
    assert "fpkeep" in manifest                                         # but NOT pruned
    assert lookup_brain(db_session, str(tmp_path), "fpkeep") == b.id    # still reusable with a session


def test_malformed_brain_id_is_pruned(tmp_path, db_session):
    """A positively-invalid entry (brain_id not a UUID) is pruned on lookup."""
    (tmp_path / "brains.json").write_text(json.dumps({"fpbad": {"brain_id": "not-a-uuid"}}))
    assert lookup_brain(db_session, str(tmp_path), "fpbad") is None
    manifest = json.loads((tmp_path / "brains.json").read_text())
    assert "fpbad" not in manifest


def test_all_entries_returns_whole_manifest(tmp_path):
    """all_entries powers the stale-reason diagnostic: empty dir → {}, every recorded entry present."""
    assert all_entries(str(tmp_path)) == {}                 # nothing recorded yet
    record_brain(str(tmp_path), "fp1", uuid.uuid4(), {"corpus": "x"})
    record_brain(str(tmp_path), "fp2", uuid.uuid4(), {"corpus": "y"})
    entries = all_entries(str(tmp_path))
    assert set(entries) == {"fp1", "fp2"}
    assert entries["fp1"]["components"] == {"corpus": "x"}
