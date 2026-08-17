"""import_brain's tenant/owner stamp — the engine-visible half.

The export→import→rebuild loop must let an imported brain land correctly WALLED as the caller's
when an external layer enforces per-tenant isolation, so a self-host→isolated upgrade "just works".
The load-bearing gap: the Brain row is a top-tier row — an external before_flush stamper SKIPS it
(only child rows are auto-stamped). So import_brain MUST explicitly set the Brain row's owner_id
(AUTHORITATIVE for derive_tenant_for_job: brain.owner_id → identities[owner_id].tenant_id) AND
tenant_id (denormalized fallback). Re-importing over an EXISTING brain must NEVER clobber its
owner/tenant to a different tenant — mirroring the existing auto_write / embed_model_id "never
clobber" guards.

These engine-side tests need NO stamper (the Brain-row stamp is explicit, provable without any
external layer) and prove:
  * byte-identical: import with NO tenant_id leaves Brain.tenant_id/owner_id + children tenant_id as
    today (None),
  * a FRESH import with tenant_id=T/owner_id=O stamps the Brain row explicitly,
  * a re-import over an EXISTING brain KEEPS its owner/tenant.
The queryable-under-isolation proof (children stamped via tenant_scope + the stamper) lives with the
external layer's own suite.
"""
import json
import uuid

import pytest

from stoa.bundle.export import export_full
from stoa.bundle.importer import import_brain
from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.models import Brain, Chunk, Identity as IdentityRow, Node, Source
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain


def _build_and_export(session, tmp, *, owner_id=None):
    """Build a small brain via a real ingest, export its bundle, return (brain_id, storage)."""
    settings = Settings(_env_file=None, storage_fs_root=str(tmp))
    storage = FilesystemStorage(root=str(tmp))
    b = create_brain(session, name="B", owner_id=owner_id); session.flush()
    payload = json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Engineer"},
                     {"name": "Acme", "type": "org", "summary": ""}],
        "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
        "claims": [{"entity": "Alice", "text": "Joined Acme in 2020"}],
    })
    ingest(session=session, settings=settings, storage=storage, converter=MarkItDownConverter(),
           llm=FakeLLM(responses=[payload]), brain_id=b.id, filename="src.txt",
           raw_bytes=b"Alice joined Acme in 2020.", context_note="n",
           description="seed", denoise=False, mode="auto")
    session.flush()
    export_full(session, storage, b.id, embedding_model_id="fake-embedding")
    return b.id, storage


def _seed_identity(session, *, tenant_id) -> uuid.UUID:
    """Seed one identities row so a brain.owner_id FK (→ identities.id) resolves."""
    iid = uuid.uuid4()
    session.add(IdentityRow(id=iid, subject=f"oidc|{iid}", email="x@x.io",
                            display_name="X", tenant_id=tenant_id))
    session.flush()
    return iid


def test_oss_import_leaves_tenant_none_byte_identical(db_session, tmp_path):
    """The byte-identical guard: a plain import (no tenant_id/owner_id passed) leaves the Brain row's
    tenant_id/owner_id and every child's tenant_id NULL, exactly as today. Must hold BEFORE and AFTER
    the tenant-stamp change (the whole point of the inert default)."""
    bid, storage = _build_and_export(db_session, tmp_path)
    # snapshot today's owner_id (create_brain with no owner → None)
    owner_before = db_session.get(Brain, bid).owner_id
    assert owner_before is None

    db_session.delete(db_session.get(Brain, bid)); db_session.flush()
    import_brain(db_session, storage, FakeLLM(responses=[]), bid)
    db_session.flush()

    brain = db_session.get(Brain, bid)
    assert brain is not None
    assert brain.tenant_id is None, "OSS import must leave the Brain row tenant_id NULL (byte-identical)"
    assert brain.owner_id is None, "OSS import must leave the Brain row owner_id NULL (byte-identical)"
    # No stamper in OSS → children stay NULL.
    for src in db_session.query(Source).filter_by(brain_id=bid):
        assert src.tenant_id is None
    for node in db_session.query(Node).filter_by(brain_id=bid):
        assert node.tenant_id is None
    assert db_session.query(Chunk).filter_by(brain_id=bid).count() > 0
    for ch in db_session.query(Chunk).filter_by(brain_id=bid):
        assert ch.tenant_id is None


def test_import_with_tenant_stamps_brain_row(db_session, tmp_path):
    """The engine-visible half: a FRESH import with tenant_id=T/owner_id=O stamps the Brain row
    with BOTH — provable WITHOUT any external stamper (the Brain row is a top-tier row and stamped
    explicitly here). owner_id is the load-bearing one: derive_tenant_for_job resolves a brain's
    tenant via brain.owner_id → identity.tenant_id."""
    T = uuid.uuid4()
    O = _seed_identity(db_session, tenant_id=T)
    bid, storage = _build_and_export(db_session, tmp_path)
    # Fresh DB: drop the brain row (CASCADE clears children); the bundle stays on disk.
    db_session.delete(db_session.get(Brain, bid)); db_session.flush()
    assert db_session.get(Brain, bid) is None

    import_brain(db_session, storage, FakeLLM(responses=[]), bid, tenant_id=T, owner_id=O)
    db_session.flush()

    brain = db_session.get(Brain, bid)
    assert brain is not None
    assert brain.tenant_id == T, "a fresh import must stamp the Brain row's tenant_id (denormalized fallback)"
    assert brain.owner_id == O, "a fresh import must stamp the Brain row's owner_id (RT-1: authoritative)"


def test_import_rejects_one_sided_tenant_owner(db_session, tmp_path):
    """Both-or-neither contract: passing exactly ONE of tenant_id/owner_id would stamp a brain
    inconsistently (tenant set / owner None, or vice versa) — a footgun. import_brain must fail LOUD
    on a one-sided call rather than land a half-resolved brain."""
    bid, storage = _build_and_export(db_session, tmp_path)
    with pytest.raises(ValueError, match="both or neither"):
        import_brain(db_session, storage, FakeLLM(responses=[]), bid, tenant_id=uuid.uuid4())
    with pytest.raises(ValueError, match="both or neither"):
        import_brain(db_session, storage, FakeLLM(responses=[]), bid, owner_id=uuid.uuid4())


def test_reimport_does_not_clobber_existing_brain_tenant(db_session, tmp_path):
    """RT-7: re-importing over an EXISTING brain must NOT reassign its owner_id/tenant_id to a
    different tenant — mirrors the auto_write / embed_model_id "never clobber an existing brain"
    guards. Only a FRESH brain (existing is None) takes the passed owner/tenant."""
    T1, T2 = uuid.uuid4(), uuid.uuid4()
    O1 = _seed_identity(db_session, tenant_id=T1)
    O2 = _seed_identity(db_session, tenant_id=T2)
    # Build+export a brain, then stamp it as owned by O1/T1 (the existing, legitimate owner).
    bid, storage = _build_and_export(db_session, tmp_path)
    existing = db_session.get(Brain, bid)
    existing.owner_id = O1
    existing.tenant_id = T1
    db_session.flush()

    # Re-import the SAME brain_id armed as a DIFFERENT tenant/owner (T2/O2) — the attempted takeover.
    import_brain(db_session, storage, FakeLLM(responses=[]), bid, tenant_id=T2, owner_id=O2)
    db_session.flush()

    brain = db_session.get(Brain, bid)
    assert brain.owner_id == O1, "RT-7: an EXISTING brain KEEPS its owner_id (never clobbered to O2)"
    assert brain.tenant_id == T1, "RT-7: an EXISTING brain KEEPS its tenant_id (never clobbered to T2)"
