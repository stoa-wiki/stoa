"""Backend TDD — the downloadable-zip export format: POST /brains/{id}/export?format=zip.

The zip is the FULL portable bundle (raw originals + processed markdown + wiki pages +
knowledge-graph JSON), streamed as `application/zip` with a `Content-Disposition: attachment;
filename="<brain>.zip"` header. It is OWNER-gated by the SAME `require_brain_owner()` as the other
export formats — a read-grantee AND a write-grantee are BOTH 403'd (mirrors the export gate matrix in
test_api_brains.py). Hygiene (access-shaped): the zip contains ONLY this brain's content — never
instance settings/credentials, never another brain's data, never a traversal-unsafe entry path.
"""
from __future__ import annotations

import contextlib
import io
import json
import uuid
import zipfile

from stoa.config import Settings
from stoa.ingest.pipeline import ingest
from stoa.providers.document import MarkItDownConverter
from stoa.providers.llm import FakeLLM
from stoa.providers.storage import FilesystemStorage
from stoa.repository import create_brain

_EXTRACTION = json.dumps({
    "entities": [{"name": "Alice", "type": "person", "summary": "Engineer"},
                 {"name": "Acme", "type": "org", "summary": ""}],
    "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
    "claims": [{"entity": "Alice", "text": "Joined Acme in 2020"}],
})


@contextlib.contextmanager
def _export_providers(client_db, tmp_path):
    """Install ONE shared FilesystemStorage (rooted at tmp_path) + a FakeLLM as the export route's
    providers, and hand the storage instance back so tests can ingest into the SAME root the route
    reads from."""
    from stoa.api import deps
    app = client_db._stoa_app
    storage = FilesystemStorage(root=str(tmp_path))
    app.dependency_overrides[deps.get_storage_dep] = lambda: storage
    app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[])
    try:
        yield storage
    finally:
        app.dependency_overrides.pop(deps.get_storage_dep, None)
        app.dependency_overrides.pop(deps.get_llm_dep, None)


def _ingest_brain(client_db, storage, tmp_path, *, name, raw_bytes):
    """Create + ingest one source into a brain against the client's DB + the shared storage root, so
    the on-disk bundle (raw / markdown / graph / wiki / brain.json) actually exists. Returns the
    brain id (str). None-mode → the brain is NULL-owner → the implicit owner exports it (200)."""
    settings = Settings(_env_file=None, storage_fs_root=str(tmp_path))
    s = client_db._stoa_session_factory()
    b = create_brain(s, name=name); s.flush()
    ingest(session=s, settings=settings, storage=storage, converter=MarkItDownConverter(),
           llm=FakeLLM(responses=[_EXTRACTION]), brain_id=b.id, filename="src.txt",
           raw_bytes=raw_bytes, context_note="n", description="seed", denoise=False, mode="auto")
    s.commit()
    bid = str(b.id)
    s.close()
    return bid


# ── owner → 200, valid application/zip, filename header, full-bundle contents ───────────────────
def test_export_zip_owner_200_streams_full_bundle(client_db, tmp_path):
    with _export_providers(client_db, tmp_path) as storage:
        bid = _ingest_brain(client_db, storage, tmp_path, name="My Research",
                            raw_bytes=b"Alice joined Acme in 2020. ALPHA_MARKER")
        r = client_db.post(f"/brains/{bid}/export?format=zip")
        assert r.status_code == 200, r.text
        assert r.headers["content-type"] == "application/zip"
        cd = r.headers["content-disposition"]
        assert "attachment" in cd and 'filename="My Research.zip"' in cd, cd

        zf = zipfile.ZipFile(io.BytesIO(r.content))
        assert zf.testzip() is None                       # a structurally valid zip
        names = zf.namelist()
        # the full portable bundle: manifest + graph JSON + raw originals + processed md + wiki
        assert "brain.json" in names
        assert any(n.startswith("graph/") and n.endswith(".jsonl") for n in names), names
        assert any(n.startswith("raw/") for n in names), names
        assert any(n.startswith("markdown/") for n in names), names
        assert any(n.startswith("wiki/") for n in names), names
        # raw original bytes survive verbatim
        raw_name = next(n for n in names if n.startswith("raw/"))
        assert b"Alice joined Acme in 2020." in zf.read(raw_name)
        # knowledge-graph JSON carries the extracted node
        assert b"Alice" in zf.read("graph/nodes.jsonl")
        # entries are relative + traversal-safe (no absolute, no `..` segment)
        assert all(not n.startswith("/") and ".." not in n.split("/") for n in names), names


def test_export_zip_filename_falls_back_to_id_when_name_unsafe(client_db, tmp_path):
    """A brain name that sanitizes to nothing (no ASCII alphanumerics) falls back to the brain id so
    the download always has a safe, non-empty filename."""
    with _export_providers(client_db, tmp_path):
        s = client_db._stoa_session_factory()
        b = create_brain(s, name="🎉🎉🎉"); s.commit()
        bid = str(b.id)
        s.close()
        r = client_db.post(f"/brains/{bid}/export?format=zip")
        assert r.status_code == 200, r.text
        assert r.headers["content-type"] == "application/zip"
        assert f'filename="{bid}.zip"' in r.headers["content-disposition"]


# ── owner gate: BOTH a read-grantee and a write-grantee are 403'd (mirrors test_api_brains.py) ───
def _seed_owner_and_brain(client_db, *, owner_subject):
    from stoa.models import Brain, Identity as IdentityRow
    s = client_db._stoa_session_factory()
    owner = IdentityRow(subject=owner_subject, email=f"{owner_subject}@x.io", is_owner=True)
    s.add(owner); s.commit()
    b = Brain(name="research", owner_id=owner.id)
    s.add(b); s.commit()
    owner_id, bid = owner.id, str(b.id)
    s.close()
    return owner_id, bid


def _grantee_token(client_db, brain_id, *, subject, role, scope):
    from stoa.auth.tokens import mint_token
    from stoa.models import Identity as IdentityRow
    from stoa.repository_auth import add_grant
    s = client_db._stoa_session_factory()
    who = IdentityRow(subject=subject, email=f"{subject}@x.io", is_owner=False)
    s.add(who); s.commit()
    add_grant(s, uuid.UUID(brain_id), who.id, role); s.commit()
    raw, _ = mint_token(s, who.id, name="tok", scope=scope, brain_scope=None); s.commit()
    s.close()
    return raw


def test_export_zip_read_grantee_forbidden(client_db, tmp_path, monkeypatch):
    from stoa.api import deps
    with _export_providers(client_db, tmp_path):
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        _, bid = _seed_owner_and_brain(client_db, owner_subject="oidc|zip-own1")
        raw = _grantee_token(client_db, bid, subject="oidc|zip-reader", role="read", scope="read")
        r = client_db.post(f"/brains/{bid}/export?format=zip",
                           headers={"Authorization": f"Bearer {raw}"})
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 403, f"read-grantee downloaded the zip: {r.status_code} {r.text!r}"


def test_export_zip_write_grantee_non_owner_forbidden(client_db, tmp_path, monkeypatch):
    from stoa.api import deps
    with _export_providers(client_db, tmp_path):
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        _, bid = _seed_owner_and_brain(client_db, owner_subject="oidc|zip-own2")
        raw = _grantee_token(client_db, bid, subject="oidc|zip-writer", role="write", scope="write")
        r = client_db.post(f"/brains/{bid}/export?format=zip",
                           headers={"Authorization": f"Bearer {raw}"})
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 403, f"write-grantee downloaded the zip: {r.status_code} {r.text!r}"


# ── hygiene: ONLY this brain's data — no other brain, no instance creds/settings ────────────────
def test_export_zip_carries_only_this_brains_data_no_secrets(client_db, tmp_path):
    with _export_providers(client_db, tmp_path) as storage:
        a_id = _ingest_brain(client_db, storage, tmp_path, name="Alpha",
                             raw_bytes=b"Alpha brain. ALPHA_MARKER content.")
        b_id = _ingest_brain(client_db, storage, tmp_path, name="Bravo",
                             raw_bytes=b"Bravo brain. BRAVO_SECRET_MARKER content.")
        # an instance-level secret living OUTSIDE any brain prefix — never part of a brain bundle
        storage.put("config/instance_secrets.txt", b"STOA_ANTHROPIC_API_KEY=sk-live-DEADBEEF")

        r = client_db.post(f"/brains/{a_id}/export?format=zip")
        assert r.status_code == 200, r.text
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        names = zf.namelist()
        blob = b"".join(zf.read(n) for n in names)

        # ONLY Alpha's content travels
        assert b"ALPHA_MARKER" in blob                        # (sanity: we captured Alpha)
        assert b"BRAVO_SECRET_MARKER" not in blob             # never another brain's data
        # never instance settings / credentials / API keys
        assert b"STOA_ANTHROPIC_API_KEY" not in blob and b"sk-live-DEADBEEF" not in blob
        # no entry references the other brain's id, the config prefix, or an unsafe path
        assert all(b_id not in n for n in names), names
        assert all(not n.startswith("config/") and "instance_secrets" not in n for n in names), names
        assert all(not n.startswith("/") and ".." not in n.split("/") for n in names), names


# ── zip-slip: a crafted BACKSLASH-traversal key is dropped (red-team HIGH) ───────────────────────
def test_export_zip_excludes_backslash_traversal_entry(client_db, tmp_path):
    """An attacker-controlled upload filename (a lower-trust WRITE-grantee ingests it; a POSIX FS treats
    `\\` as an ordinary char, so it becomes one legal key segment) must NOT land in the archive as a
    Windows/naive-extractor zip-slip that detonates on the OWNER's extraction. The entry is dropped: no
    `\\` and no `..` (either separator) survives, and its payload never enters the zip."""
    from stoa.bundle import layout
    with _export_providers(client_db, tmp_path) as storage:
        bid = _ingest_brain(client_db, storage, tmp_path, name="Guarded",
                            raw_bytes=b"clean content. CLEAN_MARKER")
        evil_key = layout.bundle_prefix(uuid.UUID(bid)) + "raw/crafted/..\\..\\..\\..\\evil.txt"
        storage.put(evil_key, b"ZIPSLIP_PAYLOAD")     # POSIX put accepts it (one segment, no POSIX `..`)
        r = client_db.post(f"/brains/{bid}/export?format=zip")
        assert r.status_code == 200, r.text
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        names = zf.namelist()
        assert all("\\" not in n for n in names), names                       # backslash dropped
        assert all(".." not in n.replace("\\", "/").split("/") for n in names), names  # traversal dropped
        blob = b"".join(zf.read(n) for n in names)
        assert b"ZIPSLIP_PAYLOAD" not in blob                                 # crafted payload excluded
        assert b"CLEAN_MARKER" in blob                                        # legit content still exported
