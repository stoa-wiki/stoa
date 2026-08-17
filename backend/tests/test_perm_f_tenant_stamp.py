"""Arm-3 cell O7 (P2) — F ingest/canonicalize × multi-user (tenant_id set).

The structural drift-guard (`test_tenant_id_columns.py`) proves the vocab tables CARRY a nullable,
indexed `tenant_id` seam — but asserts NO behaviour ("there is no behaviour yet, by design"). This
closes the behavioural hole: F's ingest/canonicalize path DOES derive the stamp from the brain
(`pipeline.py`: `tenant_id=brain.tenant_id if brain else None`), so:
  * ingest into a brain with a NON-NULL tenant_id → entity_type / relation_type rows (and the
    type_merge ledger, which inherits `loser.tenant_id`) are stamped with the brain's tenant;
  * ingest into a none-mode brain (tenant_id NULL) → those rows stay NULL, byte-identical to today.

Fast unit over the real ingest pipeline (FakeLLM); no provider network.
"""
import json
import uuid

from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.models import Brain
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain
from stoa.vocab import apply_type_merge
from stoa.vocab_models import EntityType, RelationType, TypeMerge


def _extraction():
    # Two entities (→ two entity_type rows) + one relationship (→ one relation_type row).
    return json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": ""},
                     {"name": "Acme", "type": "org", "summary": ""}],
        "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
        "claims": [],
    })


def _ingest(session, bid, tmp):
    settings = Settings(_env_file=None, storage_fs_root=str(tmp))
    ingest(session=session, settings=settings, storage=FilesystemStorage(root=str(tmp)),
           converter=MarkItDownConverter(), llm=FakeLLM(responses=[_extraction()]), brain_id=bid,
           filename="s.txt", raw_bytes=b"Alice works at Acme.", context_note="n", description="d",
           denoise=False, mode="auto")
    session.flush()


def test_multiuser_ingest_stamps_vocab_rows_with_brain_tenant(db_session, tmp_path):
    tenant = uuid.uuid4()
    b = create_brain(db_session, name="B")
    b.tenant_id = tenant
    db_session.flush()

    _ingest(db_session, b.id, tmp_path)

    etypes = db_session.query(EntityType).filter_by(brain_id=b.id).all()
    rtypes = db_session.query(RelationType).filter_by(brain_id=b.id).all()
    assert len(etypes) == 2, f"expected person+org entity types, got {[e.canonical_label for e in etypes]}"
    assert len(rtypes) == 1, f"expected the works_at relation type, got {[r.canonical_label for r in rtypes]}"
    assert all(e.tenant_id == tenant for e in etypes), "entity_type rows must carry the brain's tenant"
    assert all(r.tenant_id == tenant for r in rtypes), "relation_type rows must carry the brain's tenant"

    # type_merge ledger inherits the loser's tenant → the stamp survives a merge too.
    loser, winner = etypes[0], etypes[1]
    apply_type_merge(db_session, loser.id, winner.id, reason="o7 tenant stamp")
    db_session.flush()
    ledger = db_session.query(TypeMerge).filter_by(loser_id=loser.id, status="applied").one()
    assert ledger.tenant_id == tenant, "the type_merge ledger row must carry the brain's tenant"


def test_none_mode_ingest_leaves_vocab_tenant_null(db_session, tmp_path):
    # A brain with no tenant (the OSS none-mode default) → vocab rows stay NULL (byte-identical).
    b = create_brain(db_session, name="B")
    db_session.flush()
    assert b.tenant_id is None

    _ingest(db_session, b.id, tmp_path)

    etypes = db_session.query(EntityType).filter_by(brain_id=b.id).all()
    rtypes = db_session.query(RelationType).filter_by(brain_id=b.id).all()
    assert etypes and rtypes
    assert all(e.tenant_id is None for e in etypes), "none-mode entity_type rows stay NULL"
    assert all(r.tenant_id is None for r in rtypes), "none-mode relation_type rows stay NULL"
