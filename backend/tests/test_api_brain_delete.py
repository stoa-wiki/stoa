"""Owner-only DATA ERASURE — DELETE /brains/{id} (the right-to-purge control).

Purges the brain + ALL child rows + inline vector embeddings (DB ON DELETE CASCADE) + EVERY blob under
the brain's storage prefix `brains/{brain_id}/` — raw uploads, processed markdown, the derived-artifact
caches (description/genre/contextualize/extraction/plan, which hold verbatim quotes + extracted
entities/claims), AND any persisted export bundle (brain.json / graph/*.jsonl / wiki/*.md).

DESTRUCTIVE, so every test runs ONLY against the ephemeral testcontainers Postgres (client_db) and a
FAKE/tmp-dir storage spy — NEVER a real S3 bucket, NEVER a shared/demo DB, NEVER the `default` AWS profile.
"""
import uuid as _uuid

from sqlalchemy import func, select

from stoa.api import deps
from stoa.auth.tokens import mint_token
from stoa.bundle.layout import brain_prefix, key_for
from stoa.models import (
    Brain, BrainGrant, Chunk, Claim, Edge, Event, Node, Page, Source,
)
from stoa.models import Identity as IdentityRow
from stoa.providers.storage import FilesystemStorage
from stoa.repository_auth import add_grant
from stoa.usage_models import UsageEvent
from stoa.vocab_models import EntityType


class _SpyStorage:
    """A storage spy over a REAL FilesystemStorage(tmp_path): records every delete(key) so a test can
    assert erasure asked the provider to remove each blob, while the on-disk files under tmp_path let it
    also confirm the bytes are actually gone. `raise_on` marks keys whose delete() should raise (the
    partial-failure test). list_prefix delegates to the real backend. NEVER touches S3 / real infra."""

    def __init__(self, root):
        self.inner = FilesystemStorage(root=str(root))
        self.deleted: list[str] = []
        self.raise_on: set[str] = set()

    def put(self, key, data):
        return self.inner.put(key, data)

    def get(self, key):
        return self.inner.get(key)

    def exists(self, key):
        return self.inner.exists(key)

    def list_prefix(self, prefix):
        return self.inner.list_prefix(prefix)

    def delete(self, key):
        self.deleted.append(key)
        if key in self.raise_on:
            raise RuntimeError(f"boom deleting {key}")
        self.inner.delete(key)


def _use_storage(client_db, spy):
    client_db._stoa_app.dependency_overrides[deps.get_storage_dep] = lambda: spy


def _drop_storage(client_db):
    client_db._stoa_app.dependency_overrides.pop(deps.get_storage_dep, None)


def _seed_full_brain(session, spy, *, owner_id=None):
    """Seed one brain (owned by owner_id, or NULL for none-mode) with the FULL on-disk footprint of a
    real ingested + exported brain under `brains/{bid}/`: raw + converted/denoised markdown (the 3
    Source URI columns), the derived-artifact caches (description/genre/contextualize/extraction/plan),
    AND a persisted export bundle (brain.json / graph/*.jsonl / wiki/*.md) — plus chunk/node/edge/claim/
    page (inline embeddings), a vocab row, a grant, an event, and a metering row. Returns (bid, keys)."""
    brain = Brain(name="Erase me", owner_id=owner_id)
    session.add(brain)
    session.flush()
    bid = brain.id
    src = Source(brain_id=bid, title="doc", status="done", storage_uri="pending")
    session.add(src)
    session.flush()
    sid = src.id
    p = f"brains/{bid}"
    keys = {
        # the 3 Source URI columns (raw + processed markdown) — these are what copy_brain shares.
        "raw": f"{p}/raw/{sid}/doc.bin",
        "converted": f"{p}/markdown/{sid}/doc.converted.md",
        "denoised": f"{p}/markdown/{sid}/doc.denoised.md",
        # derived-artifact caches — NOT named by any Source column (the old 3-URI purge missed these).
        "description": f"{p}/description/{sid}.txt",
        "genre": f"{p}/genre/{sid}.txt",
        "contextualize": f"{p}/contextualize/{sid}.txt",
        "extraction": f"{p}/extraction/{sid}.json",   # extracted entities/claims + verbatim quotes
        "plan": f"{p}/plan/{sid}.json",
        # persisted export bundle — verbatim passages (graph/chunks) + wiki projection.
        "bundle_manifest": f"{p}/brain.json",
        "bundle_graph_nodes": f"{p}/graph/nodes.jsonl",
        "bundle_graph_chunks": f"{p}/graph/chunks.jsonl",
        "bundle_wiki_entity": f"{p}/wiki/entities/acme.md",
        "bundle_wiki_index": f"{p}/wiki/index.md",
    }
    for k in keys.values():
        spy.inner.put(k, b"customer-content")
    src.storage_uri = key_for(spy, keys["raw"])
    src.converted_md_uri = key_for(spy, keys["converted"])
    src.denoised_md_uri = key_for(spy, keys["denoised"])
    session.flush()
    session.add(Chunk(brain_id=bid, source_id=sid, text="t", ordinal=0, embedding=[0.1, 0.2, 0.3]))
    node = Node(brain_id=bid, name="Acme", summary="a co", embedding=[0.1, 0.2, 0.3])
    session.add(node)
    session.flush()
    session.add(Edge(brain_id=bid, src_node_id=node.id, dst_node_id=node.id, relation="self", source_id=sid))
    session.add(Claim(brain_id=bid, node_id=node.id, text="c", source_id=sid))
    session.add(Page(brain_id=bid, path="Acme.md", body="x", embedding=[0.1, 0.2, 0.3]))
    session.add(EntityType(brain_id=bid, canonical_label="Person"))
    grantee = IdentityRow(subject=f"g|reader-{_uuid.uuid4().hex[:8]}", email="r@x.io")
    session.add(grantee)
    session.flush()
    add_grant(session, bid, grantee.id, "read")
    session.add(Event(brain_id=bid, kind="ingest", summary="seed"))
    session.add(UsageEvent(brain_id=bid, task="chat", units=1))
    session.commit()
    return bid, keys


_CHILD_MODELS = (Source, Chunk, Node, Edge, Claim, Page, BrainGrant, Event, EntityType)


def _count(session, model, bid):
    return session.execute(
        select(func.count()).select_from(model).where(model.brain_id == bid)).scalar()


def _assert_fully_purged(client_db, spy, bid, keys):
    s = client_db._stoa_session_factory()
    assert s.get(Brain, bid) is None, "brain row survived"
    for model in _CHILD_MODELS:
        assert _count(s, model, bid) == 0, f"{model.__name__} rows survived"
    # metering intentionally RETAINED (usage_events.brain_id is a bare uuid, not a cascading FK).
    assert s.execute(select(func.count()).select_from(UsageEvent)
                     .where(UsageEvent.brain_id == bid)).scalar() == 1
    s.close()
    # EVERY blob under the brain prefix — raw, markdown, derived artifacts, AND the export bundle — gone.
    assert spy.inner.list_prefix(brain_prefix(bid)) == [], "blobs survived under the brain prefix"
    assert set(spy.deleted) == set(keys.values()), "each blob key must be deleted exactly once"


def test_delete_owner_none_mode_purges_rows_vectors_derived_and_bundle_blobs(client_db, tmp_path):
    """none-mode implicit owner erases a NULL-owner brain → 204; every child row + inline vector is
    cascade-purged, EVERY blob under the prefix (raw + markdown + derived caches + export bundle) is
    deleted, and the metering rows survive."""
    spy = _SpyStorage(tmp_path)
    _use_storage(client_db, spy)
    try:
        s = client_db._stoa_session_factory()
        bid, keys = _seed_full_brain(s, spy, owner_id=None)
        s.close()

        r = client_db.delete(f"/brains/{bid}")
        assert r.status_code == 204, r.text
        assert r.content == b""
        _assert_fully_purged(client_db, spy, bid, keys)
    finally:
        _drop_storage(client_db)


def test_delete_owner_auth_on_with_write_pat_purges(client_db, tmp_path, monkeypatch):
    """auth-on: the brain's real OWNER (write PAT) erases their brain → 204, fully purged."""
    spy = _SpyStorage(tmp_path)
    _use_storage(client_db, spy)
    try:
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        s = client_db._stoa_session_factory()
        owner = IdentityRow(subject="oidc|erase-own", email="o@x.io", is_owner=True)
        s.add(owner); s.commit()
        owner_id = owner.id
        bid, keys = _seed_full_brain(s, spy, owner_id=owner_id)
        raw, _ = mint_token(s, owner_id, name="t", scope="write", brain_scope=None); s.commit()
        s.close()
        r = client_db.delete(f"/brains/{bid}", headers={"Authorization": f"Bearer {raw}"})
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 204, r.text
        _assert_fully_purged(client_db, spy, bid, keys)
    finally:
        _drop_storage(client_db)


def test_delete_instance_owner_super_admin_can_purge_others_brain(client_db, tmp_path, monkeypatch):
    """The INSTANCE owner (is_owner) may purge ANOTHER user's brain as super-admin (right-to-purge a
    departed user's brain) even with no grant → 204, fully purged."""
    spy = _SpyStorage(tmp_path)
    _use_storage(client_db, spy)
    try:
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        s = client_db._stoa_session_factory()
        instance_owner = IdentityRow(subject="oidc|inst-owner", email="admin@x.io", is_owner=True)
        other = IdentityRow(subject="oidc|other-owner", email="dep@x.io", is_owner=False)
        s.add_all([instance_owner, other]); s.commit()
        admin_id = instance_owner.id
        bid, keys = _seed_full_brain(s, spy, owner_id=other.id)
        raw, _ = mint_token(s, admin_id, name="t", scope="write", brain_scope=None); s.commit()
        s.close()
        r = client_db.delete(f"/brains/{bid}", headers={"Authorization": f"Bearer {raw}"})
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 204, r.text
        _assert_fully_purged(client_db, spy, bid, keys)
    finally:
        _drop_storage(client_db)


def _seed_owned_brain_with_chunk(client_db, *, owner_subject):
    """A real owner + a brain it owns + one chunk (to assert rows survive a denied delete)."""
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject=owner_subject, email=f"{owner_subject}@x.io", is_owner=True)
    s.add(owner); s.commit()
    owner_id = owner.id
    brain = Brain(name="Guarded", owner_id=owner_id)
    s.add(brain); s.flush()
    bid = brain.id
    src = Source(brain_id=bid, title="d", status="done", storage_uri="file://raw/x.bin")
    s.add(src); s.flush()
    s.add(Chunk(brain_id=bid, source_id=src.id, text="t", ordinal=0, embedding=[0.1, 0.2]))
    s.commit()
    s.close()
    return owner_id, bid


def _non_owner_token(client_db, bid, *, subject, role=None, scope="write"):
    """A second (non-owner) identity + optional grant on bid + a PAT. role=None = a stranger."""
    s = client_db._stoa_session_factory()
    who = IdentityRow(subject=subject, email=f"{subject}@x.io", is_owner=False)
    s.add(who); s.commit()
    if role is not None:
        add_grant(s, bid, who.id, role); s.commit()
    raw, _ = mint_token(s, who.id, name="t", scope=scope, brain_scope=None); s.commit()
    s.close()
    return raw


def _assert_denied_and_intact(client_db, bid, raw):
    r = client_db.delete(f"/brains/{bid}", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 404, f"non-owner reached erase: {r.status_code} {r.text!r}"
    s = client_db._stoa_session_factory()
    assert s.get(Brain, bid) is not None, "brain was erased by a non-owner"
    assert _count(s, Chunk, bid) == 1, "child rows were erased by a non-owner"
    s.close()


def test_delete_write_grantee_forbidden_404(client_db, tmp_path, monkeypatch):
    """A WRITE-grantee is NOT the owner — erasing is strictly more than editing content → 404
    (uniform existence-hide for a destructive op), brain + rows intact."""
    _use_storage(client_db, _SpyStorage(tmp_path))
    try:
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        _, bid = _seed_owned_brain_with_chunk(client_db, owner_subject="oidc|era-own-w")
        raw = _non_owner_token(client_db, bid, subject="oidc|era-writer", role="write", scope="write")
        _assert_denied_and_intact(client_db, bid, raw)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    finally:
        _drop_storage(client_db)


def test_delete_read_grantee_forbidden_404(client_db, tmp_path, monkeypatch):
    """A READ-grantee → 404, intact."""
    _use_storage(client_db, _SpyStorage(tmp_path))
    try:
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        _, bid = _seed_owned_brain_with_chunk(client_db, owner_subject="oidc|era-own-r")
        raw = _non_owner_token(client_db, bid, subject="oidc|era-reader", role="read", scope="read")
        _assert_denied_and_intact(client_db, bid, raw)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    finally:
        _drop_storage(client_db)


def test_delete_cross_owner_stranger_404(client_db, tmp_path, monkeypatch):
    """A stranger with NO grant → 404, intact (don't even reveal the brain exists)."""
    _use_storage(client_db, _SpyStorage(tmp_path))
    try:
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        _, bid = _seed_owned_brain_with_chunk(client_db, owner_subject="oidc|era-own-s")
        raw = _non_owner_token(client_db, bid, subject="oidc|era-stranger", role=None, scope="write")
        _assert_denied_and_intact(client_db, bid, raw)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    finally:
        _drop_storage(client_db)


def test_delete_pat_scoped_to_other_brain_404(client_db, tmp_path, monkeypatch):
    """The OWNER's own PAT, but brain-scoped to a SIBLING brain, POSTing DELETE on another brain →
    404 (token brain-scope confinement fires FIRST, before ownership — never leaks existence)."""
    _use_storage(client_db, _SpyStorage(tmp_path))
    try:
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        owner_id, target_bid = _seed_owned_brain_with_chunk(client_db, owner_subject="oidc|era-own-scope")
        s = client_db._stoa_session_factory()
        sibling = Brain(name="Sibling", owner_id=owner_id); s.add(sibling); s.commit()
        sib_id = sibling.id
        raw, _ = mint_token(s, owner_id, name="t", scope="write", brain_scope=sib_id); s.commit()
        s.close()
        _assert_denied_and_intact(client_db, target_bid, raw)
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
    finally:
        _drop_storage(client_db)


def test_delete_owner_read_only_pat_forbidden_403(client_db, tmp_path, monkeypatch):
    """Erasure is the most destructive write, so an owner's READ-ONLY PAT can NOT erase → 403
    (least privilege; reached only after ownership is established, so it leaks nothing)."""
    _use_storage(client_db, _SpyStorage(tmp_path))
    try:
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        owner_id, bid = _seed_owned_brain_with_chunk(client_db, owner_subject="oidc|era-ro")
        s = client_db._stoa_session_factory()
        raw, _ = mint_token(s, owner_id, name="t", scope="read", brain_scope=None); s.commit(); s.close()
        r = client_db.delete(f"/brains/{bid}", headers={"Authorization": f"Bearer {raw}"})
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 403, r.text
        s2 = client_db._stoa_session_factory()
        assert s2.get(Brain, bid) is not None
        s2.close()
    finally:
        _drop_storage(client_db)


def test_delete_missing_and_malformed_brain_404(client_db, tmp_path):
    _use_storage(client_db, _SpyStorage(tmp_path))
    try:
        assert client_db.delete("/brains/not-a-uuid").status_code == 404
        assert client_db.delete(f"/brains/{_uuid.uuid4()}").status_code == 404
    finally:
        _drop_storage(client_db)


def test_delete_blob_failure_still_204_and_db_purged(client_db, tmp_path):
    """A blob-delete failure must NOT surface as a 500 — the DB purge is the authoritative erasure and
    is COMMITTED before any blob is touched. Erasure returns 204, the DB is fully purged, and the OTHER
    blobs still delete (best-effort continues past the failing one, e.g. a derived-artifact key)."""
    spy = _SpyStorage(tmp_path)
    _use_storage(client_db, spy)
    try:
        s = client_db._stoa_session_factory()
        bid, keys = _seed_full_brain(s, spy, owner_id=None)
        s.close()
        spy.raise_on = {keys["extraction"]}  # one derived-artifact blob delete blows up

        r = client_db.delete(f"/brains/{bid}")
        assert r.status_code == 204, f"blob failure must not 500: {r.status_code} {r.text!r}"

        s2 = client_db._stoa_session_factory()
        assert s2.get(Brain, bid) is None
        for model in _CHILD_MODELS:
            assert _count(s2, model, bid) == 0, f"{model.__name__} survived a partial blob failure"
        s2.close()
        # best-effort attempted ALL keys (didn't stop at the failing one).
        assert set(spy.deleted) == set(keys.values())
        # only the failing blob remains on disk; everything else was removed.
        assert spy.inner.list_prefix(brain_prefix(bid)) == [keys["extraction"]]
    finally:
        _drop_storage(client_db)


def test_delete_original_skips_blob_shared_with_surviving_copy(client_db, tmp_path):
    """copy_brain() SHARES the raw/markdown blob URIs verbatim, and a COPY's storage_uri points UNDER
    the ORIGINAL brain's prefix. Erasing the ORIGINAL while a SAME-OWNER copy survives (here none-mode,
    NULL==NULL owner) must NOT delete the shared raw blob (the owner still holds a copy) — the
    same-owner guard protects it — while the original's OWN (orphaned) derived artifact IS purged."""
    spy = _SpyStorage(tmp_path)
    _use_storage(client_db, spy)
    try:
        s = client_db._stoa_session_factory()
        original = Brain(name="Original", owner_id=None); s.add(original); s.flush()
        oid = original.id
        osrc = Source(brain_id=oid, title="o", status="done", storage_uri="pending"); s.add(osrc); s.flush()
        osid = osrc.id
        shared_raw = f"brains/{oid}/raw/{osid}/doc.bin"          # shared verbatim with the copy
        orphan_extraction = f"brains/{oid}/extraction/{osid}.json"  # original-only derived artifact
        spy.inner.put(shared_raw, b"raw"); spy.inner.put(orphan_extraction, b"ex")
        osrc.storage_uri = key_for(spy, shared_raw); s.flush()
        # a surviving COPY that references the SAME raw blob (copy_brain shares storage_uri verbatim).
        copy = Brain(name="Copy", owner_id=None); s.add(copy); s.flush()
        cid = copy.id
        s.add(Source(brain_id=cid, title="c", status="done", storage_uri=key_for(spy, shared_raw)))
        s.commit(); s.close()

        r = client_db.delete(f"/brains/{oid}")
        assert r.status_code == 204, r.text

        # shared raw blob PROTECTED (a surviving copy still references it) → not deleted.
        assert spy.inner.exists(shared_raw), "shared raw blob was corrupted for the surviving copy"
        assert shared_raw not in spy.deleted
        # original-only derived artifact IS purged.
        assert not spy.inner.exists(orphan_extraction), "orphaned derived artifact survived"
        assert orphan_extraction in spy.deleted
        # the copy + its source are intact.
        s2 = client_db._stoa_session_factory()
        assert s2.get(Brain, cid) is not None
        assert _count(s2, Source, cid) == 1, "surviving copy's source was lost"
        s2.close()
    finally:
        _drop_storage(client_db)


def _seed_brain_with_raw(session, spy, *, owner_id):
    """A brain owned by owner_id + a source whose raw blob lives under its own prefix. Returns
    (brain_id, raw_key)."""
    brain = Brain(name="Primary", owner_id=owner_id); session.add(brain); session.flush()
    bid = brain.id
    src = Source(brain_id=bid, title="o", status="done", storage_uri="pending"); session.add(src); session.flush()
    raw_key = f"brains/{bid}/raw/{src.id}/doc.bin"
    spy.inner.put(raw_key, b"raw-bytes")
    src.storage_uri = key_for(spy, raw_key); session.flush()
    return bid, raw_key


def test_delete_cross_owner_copy_does_not_preserve_erased_owner_raw(client_db, tmp_path, monkeypatch):
    """GAP-1: a write-grantee B forks owner A's brain — the copy C (owned by B) shares A's raw URI
    verbatim under A's prefix. When A erases their brain, C is a CROSS-OWNER survivor and must NOT
    protect A's raw bytes, or A's most sensitive content would physically survive AND stay readable by
    B (right-to-erasure defeated). A's raw blob is DELETED (no 500); B's copy keeps its derived DB rows
    (its raw ref correctly dangles — the right consequence of A's erasure)."""
    spy = _SpyStorage(tmp_path)
    _use_storage(client_db, spy)
    try:
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        s = client_db._stoa_session_factory()
        a = IdentityRow(subject="oidc|erase-A", email="a@x.io", is_owner=True)
        b = IdentityRow(subject="oidc|copier-B", email="b@x.io", is_owner=False)
        s.add_all([a, b]); s.commit()
        a_id, b_id = a.id, b.id
        abid, raw_key = _seed_brain_with_raw(s, spy, owner_id=a_id)
        # B forks A's brain: copy C owned by B, SHARING A's raw URI verbatim (copy_brain semantics).
        copy = Brain(name="C (B's fork)", owner_id=b_id); s.add(copy); s.flush()
        cid = copy.id
        s.add(Source(brain_id=cid, title="c", status="done", storage_uri=key_for(spy, raw_key)))
        tok, _ = mint_token(s, a_id, name="t", scope="write", brain_scope=None); s.commit()
        s.close()

        r = client_db.delete(f"/brains/{abid}", headers={"Authorization": f"Bearer {tok}"})
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 204, r.text
        # A's raw bytes are GONE — a cross-owner fork does not preserve them.
        assert not spy.inner.exists(raw_key), "cross-owner copy preserved the erased owner's raw bytes"
        assert raw_key in spy.deleted
        assert spy.inner.list_prefix(brain_prefix(abid)) == []
        # B's copy keeps its DB rows (dangling raw ref is the correct consequence).
        s2 = client_db._stoa_session_factory()
        assert s2.get(Brain, cid) is not None
        assert _count(s2, Source, cid) == 1
        s2.close()
    finally:
        _drop_storage(client_db)


def test_delete_same_owner_copy_still_protects_shared_blob(client_db, tmp_path, monkeypatch):
    """GAP-1 counterpart: A's OWN copy (same owner) still PROTECTS the shared blob when A erases the
    original — A legitimately still holds a copy, so the bytes must survive for it."""
    spy = _SpyStorage(tmp_path)
    _use_storage(client_db, spy)
    try:
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        s = client_db._stoa_session_factory()
        a = IdentityRow(subject="oidc|erase-A2", email="a2@x.io", is_owner=True); s.add(a); s.commit()
        a_id = a.id
        abid, raw_key = _seed_brain_with_raw(s, spy, owner_id=a_id)
        # A's OWN copy (same owner) sharing the raw URI.
        copy = Brain(name="A copy", owner_id=a_id); s.add(copy); s.flush()
        cid = copy.id
        s.add(Source(brain_id=cid, title="c", status="done", storage_uri=key_for(spy, raw_key)))
        tok, _ = mint_token(s, a_id, name="t", scope="write", brain_scope=None); s.commit()
        s.close()

        r = client_db.delete(f"/brains/{abid}", headers={"Authorization": f"Bearer {tok}"})
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 204, r.text
        assert spy.inner.exists(raw_key), "same-owner copy's shared blob was wrongly deleted"
        assert raw_key not in spy.deleted
        s2 = client_db._stoa_session_factory()
        assert s2.get(Brain, cid) is not None
        s2.close()
    finally:
        _drop_storage(client_db)
