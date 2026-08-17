import io
import json


def _seed(client_db):
    """Create a brain and ingest a small doc via the API so it has entity pages with a
    [[wikilink]] (Alice --works_at--> Acme) and an ingest event. Returns the brain id."""
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    extraction = json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Engineer"},
                     {"name": "Acme", "type": "org", "summary": ""}],
        "relationships": [{"source": "Alice", "target": "Acme", "relation": "works_at"}],
        "claims": [{"entity": "Alice", "text": "Joined Acme in 2020"}],
    })
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[extraction])
    bid = client_db.post("/brains", json={"name": "B"}).json()["id"]
    files = [("files", ("notes.txt", io.BytesIO(b"Alice works at Acme."), "text/plain"))]
    data = {"descriptions": json.dumps(["company notes"]), "batch_context": "",
            "denoise": "false", "review": "false"}
    # Ingest now runs as a background job (202 + job_ids). Under TestClient the background
    # task completes before the POST returns, so the job is already terminal when we poll.
    r = client_db.post(f"/brains/{bid}/sources", files=files, data=data)
    assert r.status_code == 202
    job = client_db.get(f"/ingest-jobs/{r.json()['job_ids'][0]}").json()
    assert job["status"] == "done", job
    return bid


def test_list_pages_returns_catalog(client_db):
    bid = _seed(client_db)
    r = client_db.get(f"/brains/{bid}/pages")
    assert r.status_code == 200
    pages = r.json()
    paths = {p["path"] for p in pages}
    assert "entities/alice.md" in paths
    assert "entities/acme.md" in paths
    alice = next(p for p in pages if p["path"] == "entities/alice.md")
    assert alice["kind"] == "entity"
    assert alice["title"] == "Alice"       # derived from the page's "# Alice" heading
    assert "updated_at" in alice


def test_get_page_by_path_returns_body_links_backlinks(client_db):
    bid = _seed(client_db)
    r = client_db.get(f"/brains/{bid}/pages/by-path", params={"path": "entities/alice.md"})
    assert r.status_code == 200
    page = r.json()
    assert page["path"] == "entities/alice.md"
    assert "Joined Acme in 2020" in page["body"]
    # Alice links out to Acme
    assert any(l["target_path"] == "entities/acme.md" for l in page["links"])

    # Acme has a backlink from Alice
    r2 = client_db.get(f"/brains/{bid}/pages/by-path", params={"path": "entities/acme.md"})
    assert r2.status_code == 200
    assert any(bl["path"] == "entities/alice.md" for bl in r2.json()["backlinks"])


def test_get_unknown_page_is_404(client_db):
    bid = _seed(client_db)
    r = client_db.get(f"/brains/{bid}/pages/by-path", params={"path": "entities/nope.md"})
    assert r.status_code == 404


def test_pages_unknown_brain_is_404(client_db):
    r = client_db.get("/brains/not-a-uuid/pages")
    assert r.status_code == 404


def test_log_returns_events_newest_first(client_db):
    bid = _seed(client_db)
    r = client_db.get(f"/brains/{bid}/log")
    assert r.status_code == 200
    entries = r.json()
    assert len(entries) >= 1
    assert any(e["kind"] == "ingest" for e in entries)
    # newest first: timestamps are non-increasing
    ts = [e["ts"] for e in entries]
    assert ts == sorted(ts, reverse=True)
