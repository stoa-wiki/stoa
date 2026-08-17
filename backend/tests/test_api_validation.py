def test_create_brain_requires_name(api_client):
    r = api_client.post("/brains", json={})
    assert r.status_code == 422  # missing required 'name'


def test_get_brain_bad_uuid_returns_422_or_404(api_client):
    r = api_client.get("/brains/not-a-uuid")
    assert r.status_code in (400, 404, 422)
