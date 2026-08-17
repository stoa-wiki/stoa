from pathlib import Path

from fastapi.testclient import TestClient

from stoa.api.app import create_app
from stoa.api import deps


def _client_with_static(tmp_path: Path) -> TestClient:
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log('app')")
    (tmp_path / "index.html").write_text("<!doctype html><title>stoa</title>")
    # create_app reads deps._settings; point its static_dir at the temp build.
    deps._settings.static_dir = str(tmp_path)
    try:
        return TestClient(create_app())
    finally:
        deps._settings.static_dir = None  # restore for other tests


def test_serves_index_at_root(tmp_path):
    client = _client_with_static(tmp_path)
    r = client.get("/")
    assert r.status_code == 200
    assert "<title>stoa</title>" in r.text


def test_serves_index_for_client_route(tmp_path):
    # Unknown non-API path → SPA shell (client-side routing).
    client = _client_with_static(tmp_path)
    r = client.get("/brains/some-id")
    assert r.status_code == 200
    assert "<title>stoa</title>" in r.text


def test_serves_real_asset_file(tmp_path):
    client = _client_with_static(tmp_path)
    r = client.get("/assets/app.js")
    assert r.status_code == 200
    assert "console.log" in r.text


def test_unknown_api_path_is_404_not_spa(tmp_path):
    client = _client_with_static(tmp_path)
    r = client.get("/api/does-not-exist")
    assert r.status_code == 404


def test_client_route_starting_with_api_letters_is_spa(tmp_path):
    # A client-side route that merely begins with the letters "api" (e.g. /apidocs) is NOT an
    # API path — it must fall through to the SPA shell, not 404. Guards the exact "api" / "api/"
    # matcher against the over-broad startswith("api").
    client = _client_with_static(tmp_path)
    r = client.get("/apidocs")
    assert r.status_code == 200
    assert "<title>stoa</title>" in r.text


def test_path_traversal_does_not_escape_static_root(tmp_path):
    # A file sibling to the static root must NOT be served via "../" (percent-encoded or not):
    # Starlette decodes %2e%2e into full_path without normalizing it, so the catch-all must
    # confirm the resolved candidate stays inside root, else fall through to the SPA shell.
    secret = tmp_path.parent / "SECRET_OUTSIDE.txt"
    secret.write_text("TOPSECRET")
    try:
        client = _client_with_static(tmp_path)
        for p in ("/../SECRET_OUTSIDE.txt", "/%2e%2e/SECRET_OUTSIDE.txt", "/..%2fSECRET_OUTSIDE.txt"):
            r = client.get(p)
            assert "TOPSECRET" not in r.text, f"leaked outside-root file via {p!r}"
            assert "<title>stoa</title>" in r.text  # served the SPA shell instead
    finally:
        secret.unlink(missing_ok=True)


def test_no_static_dir_means_api_only(tmp_path):
    # With static_dir unset (the dev/test default), the app builds and the root is a 404,
    # never a crash — backend unit tests must not require a frontend build.
    deps._settings.static_dir = None
    client = TestClient(create_app())
    assert client.get("/").status_code == 404
    assert client.get("/api/health").status_code == 200
