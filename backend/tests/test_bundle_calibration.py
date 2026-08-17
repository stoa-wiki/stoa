"""Bundle import trust boundary for per-embedder calibration.

The importer NEVER trusts a bundle-supplied calibration: on import it RE-DERIVES the calibration for
the importing brain's embedder (table-first, else probe). This (a) closes the trust hole — a malicious
bundle can't plant suggest_sim=0.99 (suppress every merge) or contradiction_max_distance=0.0 (skip
every contradiction check) — and (b) is more portable (correct knobs for wherever the brain lands).
"""
import json
import uuid

from stoa.bundle import layout
from stoa.bundle.export import export_full
from stoa.bundle.importer import import_brain
from stoa.models import Brain
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain

_TITAN = "bedrock/amazon.titan-embed-text-v2:0"
_TITAN_CALIB = {"suggest_sim": 0.18, "high_sim": 0.92, "contradiction_max_distance": 0.80,
                "seed_max_distance": 0.25, "separable": False}


def _export_titan_brain(db_session, storage):
    b = create_brain(db_session, name="B", embed_model_id=_TITAN, embed_dim=1024,
                     calibrated_thresholds=_TITAN_CALIB)
    db_session.flush()
    export_full(db_session, storage, b.id, embedding_model_id=_TITAN)
    return b.id


def _poke_manifest(storage, brain_id, **brain_overrides):
    key = layout.brain_json_key(brain_id)
    manifest = json.loads(storage.get(key))
    manifest["brain"].update(brain_overrides)
    storage.put(key, json.dumps(manifest).encode("utf-8"))


def _reimport_fresh(db_session, storage, brain_id):
    # Delete then import so `existing is None` (a genuine fresh cross-instance import).
    db_session.delete(db_session.get(Brain, brain_id))
    db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), brain_id)
    db_session.flush()
    return db_session.get(Brain, brain_id)


def test_malicious_bundle_calibration_does_not_take_effect(db_session, tmp_path):
    storage = FilesystemStorage(root=str(tmp_path))
    bid = _export_titan_brain(db_session, storage)
    # An attacker hand-edits brain.json to plant dangerous knobs.
    _poke_manifest(storage, bid, calibrated_thresholds={
        "suggest_sim": 0.99, "high_sim": 0.99, "contradiction_max_distance": 0.0, "separable": True})
    brain = _reimport_fresh(db_session, storage, bid)
    # The planted value is IGNORED; the importer re-derived Titan's (table) knobs.
    assert brain.calibrated_thresholds == _TITAN_CALIB
    assert brain.calibrated_thresholds["suggest_sim"] != 0.99
    assert brain.calibrated_thresholds["contradiction_max_distance"] != 0.0


def test_import_re_derives_calibration_even_when_bundle_omits_it(db_session, tmp_path):
    storage = FilesystemStorage(root=str(tmp_path))
    bid = _export_titan_brain(db_session, storage)
    # Honest bundle: export doesn't carry calibration at all → import still populates it (re-derived).
    manifest = json.loads(storage.get(layout.brain_json_key(bid)))
    assert "calibrated_thresholds" not in manifest["brain"]   # never serialized
    brain = _reimport_fresh(db_session, storage, bid)
    assert brain.calibrated_thresholds == _TITAN_CALIB


def test_import_unknown_embedder_leaves_calibration_null_without_crashing(db_session, tmp_path):
    storage = FilesystemStorage(root=str(tmp_path))
    # A brain pinned to an unknown embedder: fake llm can't produce a usable probe distribution →
    # calibration best-effort → NULL (Settings fallback), and import still succeeds.
    b = create_brain(db_session, name="U", embed_model_id="mystery/embedder-x", embed_dim=1024)
    db_session.flush()
    export_full(db_session, storage, b.id, embedding_model_id="mystery/embedder-x")
    brain = _reimport_fresh(db_session, storage, b.id)
    assert brain.calibrated_thresholds is None
