"""An enqueue seam so an external layer can swap in a durable queue (Celery/SQS) without forking the engine.
Default = run the site's own run-later primitive inline (byte-identical). The seam hands the
external layer the JOB IDENTITY (job_id/kind) + a same-process fallback, never a closure over live providers —
so a real queue can reconstruct worker-side from IngestJob.job_input."""
import uuid

from stoa.ingest import dispatch


def teardown_function():
    dispatch.set_dispatcher(None)  # never leak a test dispatcher process-globally


def test_default_runs_the_fallback_inline():
    ran = {}
    dispatch.dispatch(lambda: ran.setdefault("ran", True), job_id=uuid.uuid4(), kind="analyze")
    assert ran == {"ran": True}


def test_installed_dispatcher_intercepts_with_identity():
    seen = {}
    def _fake(run, *, job_id, kind):
        seen.update(job_id=job_id, kind=kind)  # overlay enqueues by identity; does NOT call run()
    dispatch.set_dispatcher(_fake)
    called = {}
    jid = uuid.uuid4()
    dispatch.dispatch(lambda: called.setdefault("x", 1), job_id=jid, kind="reembed")
    assert seen == {"job_id": jid, "kind": "reembed"}
    assert called == {}


def test_api_ingest_still_terminal_synchronously_with_no_dispatcher(client_db):
    """The wiring bar: with NO dispatcher installed the default MUST call the site's
    `run` INLINE during the request, so at the /api site the BackgroundTask is registered while the
    request is in flight and runs synchronously before the response returns under TestClient. So a
    posted analyze job is already in a terminal state by the time the caller can poll it — the exact
    timing the pre-seam code had (mirrors test_api_ingest.test_ingest_uploads_and_commits)."""
    import io
    import json
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Eng"}],
        "relationships": [],
        "claims": [{"entity": "Alice", "text": "Joined Acme in 2020"}],
    })])
    b = client_db.post("/brains", json={"name": "B"}).json()
    files = [("files", ("notes.txt", io.BytesIO(b"Alice joined Acme in 2020."), "text/plain"))]
    data = {"descriptions": json.dumps(["company notes"]), "batch_context": "",
            "denoise": "false", "review": "false"}
    r = client_db.post(f"/brains/{b['id']}/sources", files=files, data=data)
    assert r.status_code == 202
    job_id = r.json()["job_ids"][0]
    # No await/poll loop: the seam's default ran the analyze inline, so it's already terminal.
    body = client_db.get(f"/ingest-jobs/{job_id}").json()
    assert body["status"] == "done"
    assert body["result"]["committed"] is True
