from __future__ import annotations

import uuid as _uuid

from stoa.api.deps import get_storage_dep


class _FakeStorage:
    def __init__(self, blobs):
        self._b = blobs

    def get(self, uri):
        if uri not in self._b:
            raise FileNotFoundError(uri)
        return self._b[uri]


def _seed(client_db, *, denoised_uri=None, raw_uri="raw://x", with_chunks=False):
    from stoa.models import Chunk, Source
    b = client_db.post("/brains", json={"name": "C"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="Doc", storage_uri=raw_uri, denoised_md_uri=denoised_uri,
                 status="ingested", content_type="spec", description="a short description")
    s.add(src); s.flush()
    if with_chunks:
        s.add(Chunk(brain_id=bid, source_id=src.id, text="chunk one", ordinal=0))
        s.add(Chunk(brain_id=bid, source_id=src.id, text="chunk two", ordinal=1))
    s.commit(); sid = str(src.id); s.close()
    return b, sid


def test_denoised_variant_returns_markdown(client_db):
    b, sid = _seed(client_db, denoised_uri="den://d")
    client_db.app.dependency_overrides[get_storage_dep] = lambda: _FakeStorage({"den://d": b"# Denoised\ncleaned text"})
    try:
        r = client_db.get(f"/brains/{b['id']}/sources/{sid}/content?variant=denoised")
    finally:
        client_db.app.dependency_overrides.pop(get_storage_dep, None)
    assert r.status_code == 200
    body = r.json()
    assert body["variant"] == "denoised" and body["format"] == "markdown"
    assert "cleaned text" in body["text"]


def test_raw_variant_returns_original(client_db):
    b, sid = _seed(client_db, raw_uri="raw://r")
    client_db.app.dependency_overrides[get_storage_dep] = lambda: _FakeStorage({"raw://r": b"RAW ORIGINAL TEXT"})
    try:
        r = client_db.get(f"/brains/{b['id']}/sources/{sid}/content?variant=raw")
    finally:
        client_db.app.dependency_overrides.pop(get_storage_dep, None)
    assert r.status_code == 200 and r.json()["text"] == "RAW ORIGINAL TEXT"


def test_denoised_missing_falls_back_to_passages_with_note(client_db):
    b, sid = _seed(client_db, denoised_uri=None, with_chunks=True)  # no denoised, but has chunks
    # storage still needed for the raw fallback attempt? no — denoised=None skips storage, converted=None too → passages.
    client_db.app.dependency_overrides[get_storage_dep] = lambda: _FakeStorage({})
    try:
        r = client_db.get(f"/brains/{b['id']}/sources/{sid}/content?variant=denoised")
    finally:
        client_db.app.dependency_overrides.pop(get_storage_dep, None)
    assert r.status_code == 200
    body = r.json()
    assert "chunk one" in body["text"] and body["note"]   # fell back to passages + honest note


def test_raw_binary_returns_typed_note_not_bytes(client_db):
    b, sid = _seed(client_db, raw_uri="raw://pdf")
    client_db.app.dependency_overrides[get_storage_dep] = lambda: _FakeStorage({"raw://pdf": b"\x89PDF\x00\xff\xfe binary"})
    try:
        r = client_db.get(f"/brains/{b['id']}/sources/{sid}/content?variant=raw")
    finally:
        client_db.app.dependency_overrides.pop(get_storage_dep, None)
    assert r.status_code == 200
    body = r.json()
    assert body["is_binary"] is True and body["text"] == "" and body["note"]


def test_unknown_source_404(client_db):
    b, _ = _seed(client_db)
    r = client_db.get(f"/brains/{b['id']}/sources/{_uuid.uuid4()}/content")
    assert r.status_code == 404


def test_cross_brain_404(client_db):
    b1, sid = _seed(client_db)
    b2 = client_db.post("/brains", json={"name": "Two"}).json()
    r = client_db.get(f"/brains/{b2['id']}/sources/{sid}/content")
    assert r.status_code == 404


def test_reads_scheme_prefixed_uris_via_real_filesystem_storage(client_db, tmp_path):
    """Regression for the real-storage 502: ingest stores the scheme-prefixed value that
    storage.put() RETURNS (file://KEY), but storage.get() expects a BARE key. A _FakeStorage
    keyed on verbatim strings masks this — a real FilesystemStorage raises KeyError → 502.
    The endpoint must normalize the stored URI through uri_to_key() before storage.get()."""
    from stoa.models import Source
    from stoa.providers.storage import FilesystemStorage

    storage = FilesystemStorage(root=str(tmp_path))
    # put() RETURNS the scheme-prefixed value ingest actually persists in the Source columns.
    den_uri = storage.put("brains/x/denoised.md", b"# Real denoised\ncleaned")
    raw_uri = storage.put("brains/x/raw.txt", b"RAW REAL")
    assert den_uri == "file://brains/x/denoised.md"  # confirm the scheme prefix is what we store

    b = client_db.post("/brains", json={"name": "RealFS"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="Doc", storage_uri=raw_uri, denoised_md_uri=den_uri,
                 status="ingested", content_type="spec", description="desc")
    s.add(src); s.flush(); sid = str(src.id); s.commit(); s.close()

    client_db.app.dependency_overrides[get_storage_dep] = lambda: storage
    try:
        rd = client_db.get(f"/brains/{b['id']}/sources/{sid}/content?variant=denoised")
        rr = client_db.get(f"/brains/{b['id']}/sources/{sid}/content?variant=raw")
    finally:
        client_db.app.dependency_overrides.pop(get_storage_dep, None)
    assert rd.status_code == 200, rd.text          # FAILS with 502 before the fix
    assert "cleaned" in rd.json()["text"]
    assert rr.status_code == 200, rr.text
    assert rr.json()["text"] == "RAW REAL"
