from __future__ import annotations

import uuid as _uuid

from stoa.api.deps import get_storage_dep


class _FakeStorage:
    def __init__(self, blobs):
        self._b = blobs

    def get(self, key):
        if key not in self._b:
            raise FileNotFoundError(key)
        return self._b[key]


def _seed(client_db, *, title="report.pdf", raw_key="raw/x"):
    from stoa.models import Source
    b = client_db.post("/brains", json={"name": "R"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    # storage_uri holds the SCHEME-PREFIXED value the provider returns (file://<key>)
    src = Source(brain_id=bid, title=title, storage_uri=f"file://{raw_key}", status="ingested",
                 content_type="spec")
    s.add(src); s.flush(); sid = str(src.id); s.commit(); s.close()
    return b, sid, raw_key


def test_raw_streams_the_original_with_download_headers(client_db):
    b, sid, key = _seed(client_db)
    client_db.app.dependency_overrides[get_storage_dep] = lambda: _FakeStorage({key: b"%PDF-1.4 ...bytes..."})
    try:
        r = client_db.get(f"/brains/{b['id']}/sources/{sid}/raw")
    finally:
        client_db.app.dependency_overrides.pop(get_storage_dep, None)
    assert r.status_code == 200
    assert r.content == b"%PDF-1.4 ...bytes..."
    assert "attachment" in r.headers["content-disposition"]
    assert "report.pdf" in r.headers["content-disposition"]
    assert r.headers["content-type"].startswith("application/pdf")   # from mimetypes on .pdf


def test_raw_unknown_source_404(client_db):
    b, _, _ = _seed(client_db)
    assert client_db.get(f"/brains/{b['id']}/sources/{_uuid.uuid4()}/raw").status_code == 404


def test_raw_cross_brain_404(client_db):
    b1, sid, key = _seed(client_db)
    client_db.app.dependency_overrides[get_storage_dep] = lambda: _FakeStorage({key: b"x"})
    b2 = client_db.post("/brains", json={"name": "Two"}).json()
    try:
        assert client_db.get(f"/brains/{b2['id']}/sources/{sid}/raw").status_code == 404
    finally:
        client_db.app.dependency_overrides.pop(get_storage_dep, None)


def test_raw_missing_blob_is_graceful(client_db):
    b, sid, key = _seed(client_db)
    client_db.app.dependency_overrides[get_storage_dep] = lambda: _FakeStorage({})  # blob gone
    try:
        r = client_db.get(f"/brains/{b['id']}/sources/{sid}/raw")
    finally:
        client_db.app.dependency_overrides.pop(get_storage_dep, None)
    assert r.status_code in (404, 502)   # graceful, not a 500/traceback


def test_raw_filename_header_sanitized(client_db):
    # a title with a CR/LF/quote must not break/inject the Content-Disposition header
    b, sid, key = _seed(client_db, title='evil"\r\nSet-Cookie: x.pdf')
    client_db.app.dependency_overrides[get_storage_dep] = lambda: _FakeStorage({key: b"x"})
    try:
        r = client_db.get(f"/brains/{b['id']}/sources/{sid}/raw")
    finally:
        client_db.app.dependency_overrides.pop(get_storage_dep, None)
    assert r.status_code == 200
    cd = r.headers["content-disposition"]
    assert "\r" not in cd and "\n" not in cd   # no header injection


def test_raw_reads_scheme_prefixed_uri_via_real_filesystem_storage(client_db, tmp_path):
    """Regression for the real-storage 502: the raw route must normalize the stored scheme-prefixed
    URI (file://KEY) through uri_to_key() before storage.get() — a real FilesystemStorage raises
    KeyError on the verbatim scheme-prefixed string, which a _FakeStorage keyed on verbatim strings
    would mask."""
    from stoa.models import Source
    from stoa.providers.storage import FilesystemStorage

    storage = FilesystemStorage(root=str(tmp_path))
    raw_uri = storage.put("brains/x/raw.pdf", b"%PDF-real-bytes")
    assert raw_uri == "file://brains/x/raw.pdf"

    b = client_db.post("/brains", json={"name": "RealFS"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="report.pdf", storage_uri=raw_uri, status="ingested",
                 content_type="spec")
    s.add(src); s.flush(); sid = str(src.id); s.commit(); s.close()

    client_db.app.dependency_overrides[get_storage_dep] = lambda: storage
    try:
        r = client_db.get(f"/brains/{b['id']}/sources/{sid}/raw")
    finally:
        client_db.app.dependency_overrides.pop(get_storage_dep, None)
    assert r.status_code == 200, r.text   # FAILS with 502 if uri_to_key isn't used
    assert r.content == b"%PDF-real-bytes"


def test_raw_path_traversal_uri_is_rejected_not_followed(client_db, tmp_path):
    """Red-team: a Source.storage_uri holding a `..` traversal must NOT read outside the storage
    root. Bytes flow through storage.get() → FilesystemStorage._full, which rejects `..` segments,
    so the route returns a graceful 502 (ValueError caught) rather than leaking /etc/passwd."""
    from stoa.models import Source
    from stoa.providers.storage import FilesystemStorage

    storage = FilesystemStorage(root=str(tmp_path))
    b = client_db.post("/brains", json={"name": "Trav"}).json()
    bid = _uuid.UUID(b["id"])
    s = client_db._stoa_session_factory()
    src = Source(brain_id=bid, title="x.pdf", storage_uri="file://../../../../etc/passwd",
                 status="ingested", content_type="spec")
    s.add(src); s.flush(); sid = str(src.id); s.commit(); s.close()

    client_db.app.dependency_overrides[get_storage_dep] = lambda: storage
    try:
        r = client_db.get(f"/brains/{b['id']}/sources/{sid}/raw")
    finally:
        client_db.app.dependency_overrides.pop(get_storage_dep, None)
    assert r.status_code == 502            # traversal blocked + caught, not a leak or a 500
    assert b"root:" not in r.content       # nothing from /etc/passwd leaked


def test_raw_nosniff_header_present(client_db):
    b, sid, key = _seed(client_db)
    client_db.app.dependency_overrides[get_storage_dep] = lambda: _FakeStorage({key: b"x"})
    try:
        r = client_db.get(f"/brains/{b['id']}/sources/{sid}/raw")
    finally:
        client_db.app.dependency_overrides.pop(get_storage_dep, None)
    assert r.status_code == 200
    assert r.headers.get("x-content-type-options") == "nosniff"
