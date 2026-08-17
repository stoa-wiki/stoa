from fastapi.testclient import TestClient

from stoa.api.app import create_app


def test_health_ok_under_api_prefix():
    client = TestClient(create_app())
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_bare_health_is_not_served():
    # Routes now live under /api; the un-prefixed path must no longer resolve to the API.
    client = TestClient(create_app())
    r = client.get("/health")
    assert r.status_code == 404
