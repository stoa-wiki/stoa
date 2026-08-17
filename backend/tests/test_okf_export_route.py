"""Backend TDD — the strictly-OKF-v0.2-conformant export format: POST /brains/{id}/export?format=okf.

The OKF bundle is a wiki-only, conformant `.zip` (concept pages + index.md + log.md), streamed as
`application/zip` with `Content-Disposition: attachment; filename="<brain>-okf.zip"`. It is OWNER-gated
by the SAME `require_brain_owner()` shared by every export format — a read-grantee AND a write-grantee
are BOTH 403'd (mirrors the export gate matrix in test_export_zip.py / test_api_brains.py).

Hygiene (access-shaped): the serializer (`stoa.bundle.okf_export.export_okf_zip_bytes`) is a PURE,
brain-scoped DB read over Node/Edge/Claim/Source/Page/Event — it never touches storage, InstanceSettings,
credentials, or another brain's rows. These tests prove that end-to-end over the real route: no cross-brain
content leaks, no instance secret travels, and the bundle carries ONLY the wiki projection (no brain.json /
graph/ / raw/ / markdown/ / wiki/ full-bundle entries).

Fixtures/helpers mirror test_export_zip.py exactly (the `client_db` + `tmp_path` + `monkeypatch` conftest
fixtures, the `_export_providers` provider install, the `_ingest_brain` seeder, and the
`_seed_owner_and_brain` + `_grantee_token` owner-gate helpers).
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
    providers, and hand the storage instance back so tests can ingest into the SAME root — and plant an
    instance secret the route must never read (the OKF serializer is a pure DB read)."""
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
    """Create + ingest one source into a brain against the client's DB + the shared storage root, so the
    brain has real Node/Edge/Claim/Source/Page/Event rows for the serializer to read. Returns the brain
    id (str). None-mode → the brain is NULL-owner → the implicit owner exports it (200)."""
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


# ── owner → 200, valid application/zip, `-okf.zip` filename header, wiki bundle contains index.md ──
def test_export_okf_owner_200_streams_conformant_bundle(client_db, tmp_path):
    with _export_providers(client_db, tmp_path) as storage:
        bid = _ingest_brain(client_db, storage, tmp_path, name="My Research",
                            raw_bytes=b"Alice joined Acme in 2020.")
        r = client_db.post(f"/brains/{bid}/export?format=okf")
        assert r.status_code == 200, r.text
        assert r.headers["content-type"] == "application/zip"
        cd = r.headers["content-disposition"]
        assert "attachment" in cd and 'filename="My Research-okf.zip"' in cd, cd

        zf = zipfile.ZipFile(io.BytesIO(r.content))
        assert zf.testzip() is None                       # a structurally valid zip
        names = zf.namelist()
        assert "index.md" in names, names                 # §8 directory listing is always emitted
        # entries are relative + traversal-safe (no absolute, no `..`, no backslash segment)
        assert all(not n.startswith("/") and ".." not in n.split("/") and "\\" not in n
                   for n in names), names


# ── owner gate: BOTH a read-grantee and a write-grantee are 403'd (mirrors test_export_zip.py) ────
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


def test_export_okf_read_grantee_forbidden(client_db, tmp_path, monkeypatch):
    from stoa.api import deps
    with _export_providers(client_db, tmp_path):
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        _, bid = _seed_owner_and_brain(client_db, owner_subject="oidc|okf-own1")
        raw = _grantee_token(client_db, bid, subject="oidc|okf-reader", role="read", scope="read")
        r = client_db.post(f"/brains/{bid}/export?format=okf",
                           headers={"Authorization": f"Bearer {raw}"})
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 403, f"read-grantee downloaded the OKF bundle: {r.status_code} {r.text!r}"


def test_export_okf_write_grantee_non_owner_forbidden(client_db, tmp_path, monkeypatch):
    from stoa.api import deps
    with _export_providers(client_db, tmp_path):
        monkeypatch.setattr(deps._settings, "auth_mode", "oidc", raising=False)
        _, bid = _seed_owner_and_brain(client_db, owner_subject="oidc|okf-own2")
        raw = _grantee_token(client_db, bid, subject="oidc|okf-writer", role="write", scope="write")
        r = client_db.post(f"/brains/{bid}/export?format=okf",
                           headers={"Authorization": f"Bearer {raw}"})
        monkeypatch.setattr(deps._settings, "auth_mode", "none", raising=False)
        assert r.status_code == 403, f"write-grantee downloaded the OKF bundle: {r.status_code} {r.text!r}"


# ── hygiene: cross-brain no-leak — brain A's OKF export never carries brain B's node content ──────
def test_export_okf_carries_only_this_brains_data(client_db, tmp_path):
    from stoa.models import Node
    with _export_providers(client_db, tmp_path) as storage:
        a_id = _ingest_brain(client_db, storage, tmp_path, name="Alpha",
                             raw_bytes=b"Alice joined Acme in 2020.")
        # Brain B gets a node with a distinctive name that WOULD render into B's bundle (concept-page
        # title + frontmatter + index entry) — but must never appear in A's export.
        b_secret_node_name = "BRAVO_DISTINCTIVE_NODE_ZEBRA_XYZ"
        s = client_db._stoa_session_factory()
        b = create_brain(s, name="Bravo"); s.flush()
        s.add(Node(brain_id=b.id, type="person", name=b_secret_node_name, summary="B-only content."))
        s.commit()
        s.close()

        r = client_db.post(f"/brains/{a_id}/export?format=okf")
        assert r.status_code == 200, r.text
        body = r.content
        zf = zipfile.ZipFile(io.BytesIO(body))
        names = zf.namelist()
        blob = b"".join(zf.read(n) for n in names)
        # A's bundle is real (has an index) but never carries B's distinctive node name — anywhere
        assert "index.md" in names, names
        assert b_secret_node_name.encode() not in body   # not in the raw response bytes
        assert b_secret_node_name.encode() not in blob    # nor in any decompressed entry
        assert all(str(b.id) not in n for n in names), names


# ── hygiene: no instance secrets travel; the OKF bundle is wiki-only (no full-bundle entries) ─────
def test_export_okf_carries_no_instance_secrets_and_is_wiki_only(client_db, tmp_path):
    """The OKF serializer is a PURE brain-scoped DB read (Node/Edge/Claim/Source/Page/Event) — it never
    reads storage or InstanceSettings, so an instance credential planted in storage (how test_export_zip
    represents instance settings) cannot leak. Also assert the wiki-only shape: no brain.json / graph/ /
    raw/ / markdown/ / wiki/ entries (those full-bundle members live only in the `format=zip` archive)."""
    with _export_providers(client_db, tmp_path) as storage:
        bid = _ingest_brain(client_db, storage, tmp_path, name="Guarded",
                            raw_bytes=b"Alice joined Acme in 2020.")
        # an instance-level secret living OUTSIDE any brain prefix — never part of a brain bundle, and the
        # OKF serializer never touches storage at all.
        storage.put("config/instance_secrets.txt", b"STOA_ANTHROPIC_API_KEY=sk-live-DEADBEEF")

        r = client_db.post(f"/brains/{bid}/export?format=okf")
        assert r.status_code == 200, r.text
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        names = zf.namelist()
        blob = b"".join(zf.read(n) for n in names)

        # never instance settings / credentials / API keys
        assert b"STOA_ANTHROPIC_API_KEY" not in blob and b"sk-live-DEADBEEF" not in blob
        assert b"STOA_ANTHROPIC_API_KEY" not in r.content and b"sk-live-DEADBEEF" not in r.content
        # wiki-only: none of the full-bundle members (`format=zip`) are present here
        for n in names:
            assert n != "brain.json", names
            assert not n.startswith(("graph/", "raw/", "markdown/", "wiki/")), names
