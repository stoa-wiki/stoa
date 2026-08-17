"""The claim valid-time columns (valid_from / valid_to / valid_precision) travel
verbatim through the portable bundle (export → import) AND through repository_copy.copy_brain, so a
transferred/copied brain keeps its time-scoped facts. A pre-existing bundle (missing the keys) imports as
undated (the .get() defaults keep the codec tolerant)."""
from datetime import datetime, timezone
import json

from stoa.bundle.export import export_full
from stoa.bundle.importer import import_brain
from stoa.bundle.serialize import claim_to_record, record_to_claim_kwargs
from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.models import Brain, Claim
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain
from stoa.repository_copy import copy_brain


def _utc(y, m=1, d=1):
    return datetime(y, m, d, tzinfo=timezone.utc)


def _extraction(entity, text, *, vf=None, vt=None, prec=None, etype="org"):
    return json.dumps({"entities": [{"name": entity, "type": etype, "summary": ""}],
                       "relationships": [],
                       "claims": [{"entity": entity, "text": text, "quote": "",
                                   "valid_from": vf, "valid_to": vt, "valid_precision": prec}]})


def _ingest(session, bid, tmp, responses, raw):
    settings = Settings(_env_file=None, storage_fs_root=str(tmp))
    ingest(session=session, settings=settings, storage=FilesystemStorage(root=str(tmp)),
           converter=MarkItDownConverter(), llm=FakeLLM(responses=responses), brain_id=bid,
           filename="s.txt", raw_bytes=raw.encode(), context_note="n", description="d",
           denoise=False, mode="auto")
    session.flush()


# ── codec: valid-time round-trips through the JSON record; a pre-C record defaults to undated ─────────
def test_claim_codec_roundtrips_valid_time():
    import uuid
    rec = {"id": str(uuid.uuid4()), "node_id": str(uuid.uuid4()), "text": "t",
           "valid_from": "2018-01-01T00:00:00+00:00", "valid_to": "2022-01-01T00:00:00+00:00",
           "valid_precision": "year"}
    kw = record_to_claim_kwargs(rec)
    assert kw["valid_from"] == _utc(2018) and kw["valid_to"] == _utc(2022)
    assert kw["valid_precision"] == "year"


def test_claim_codec_pre_c_record_defaults_to_undated():
    import uuid
    rec = {"id": str(uuid.uuid4()), "node_id": str(uuid.uuid4()), "text": "t"}  # pre-C: no valid-time keys
    kw = record_to_claim_kwargs(rec)
    assert kw["valid_from"] is None and kw["valid_to"] is None and kw["valid_precision"] is None


# ── bundle export/import round-trip ──────────────────────────────────────────────────────────────────
def test_valid_time_roundtrips_through_bundle(db_session, tmp_path):
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Acme", "Bob was CEO", vf="2018", vt="2022", prec="year")],
            "Bob was CEO of Acme from 2018 to 2022.")
    before = db_session.query(Claim).filter_by(brain_id=b.id).one()
    assert before.valid_from == _utc(2018) and before.valid_to == _utc(2022)

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    after = db_session.query(Claim).filter_by(brain_id=b.id).one()
    assert after.valid_from == _utc(2018) and after.valid_to == _utc(2022)
    assert after.valid_precision == "year"


def test_coexisting_time_scoped_claims_roundtrip(db_session, tmp_path):
    # THE WIN survives a transfer: two disjoint, contradicting-but-coexisting claims stay active + dated.
    storage = FilesystemStorage(root=str(tmp_path))
    b = create_brain(db_session, name="B"); db_session.flush()
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Acme", "Bob was CEO", vf="2018", vt="2021", prec="year")],
            "Bob was CEO of Acme 2018 to 2021.")
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Acme", "Alice was CEO", vf="2022", vt="2025", prec="year"), "CONTRADICTS"],
            "Alice was CEO of Acme 2022 to 2025.")
    assert db_session.query(Claim).filter_by(brain_id=b.id, status="active").count() == 2

    export_full(db_session, storage, b.id, embedding_model_id="fake-embedding")
    db_session.delete(db_session.get(Brain, b.id)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), b.id); db_session.flush()

    actives = db_session.query(Claim).filter_by(brain_id=b.id, status="active").all()
    assert len(actives) == 2
    assert {c.valid_from for c in actives} == {_utc(2018), _utc(2022)}


# ── repository_copy.copy_brain carries valid-time ─────────────────────────────────────────────────────
def test_copy_brain_carries_valid_time(db_session, tmp_path):
    b = create_brain(db_session, name="B"); db_session.flush()
    _ingest(db_session, b.id, tmp_path,
            [_extraction("Acme", "Bob was CEO", vf="2018", vt="2022", prec="year")],
            "Bob was CEO of Acme 2018 to 2022.")
    copy = copy_brain(db_session, b.id, name="Copy", owner_id=None); db_session.flush()
    c = db_session.query(Claim).filter_by(brain_id=copy.id).one()
    assert c.valid_from == _utc(2018) and c.valid_to == _utc(2022) and c.valid_precision == "year"
