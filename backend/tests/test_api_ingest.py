import json
import io


def test_join_context_combines_shared_and_per_file():
    from stoa.api.routes.ingest import _join_context
    assert _join_context("2024 minutes", "Q3 board") == "2024 minutes\n\nQ3 board"
    assert _join_context("2024 minutes", "") == "2024 minutes"
    assert _join_context("", "Q3 board") == "Q3 board"
    assert _join_context("", "") == ""
    assert _join_context("  ", "  ") == ""


def _extraction_json():
    return json.dumps({
        "entities": [{"name": "Alice", "type": "person", "summary": "Eng"}],
        "relationships": [],
        "claims": [{"entity": "Alice", "text": "Joined Acme in 2020"}],
    })


def _describe_json(description, genre="other"):
    """A structured DESCRIBE response (describe_source calls complete_structured first)."""
    return json.dumps({"description": description, "genre": genre})


def _post_sources(client, brain_id, files_list, *, descriptions=None, batch_context="",
                  denoise=False, review=False):
    """POST the multi-file shape. files_list: list of (filename, bytes). Returns the Response."""
    files = [("files", (name, io.BytesIO(body), "text/plain")) for name, body in files_list]
    data = {
        "descriptions": json.dumps(descriptions if descriptions is not None else []),
        "batch_context": batch_context,
        "denoise": "true" if denoise else "false",
        "review": "true" if review else "false",
    }
    return client.post(f"/brains/{brain_id}/sources", files=files, data=data)


def test_batch_creates_one_job_per_file(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])
    b = client_db.post("/brains", json={"name": "B"}).json()
    r = _post_sources(client_db, b["id"],
                      [("a.txt", b"Alice joined Acme."), ("b.txt", b"Bob joined Beta.")],
                      review=False)
    assert r.status_code == 202
    job_ids = r.json()["job_ids"]
    assert len(job_ids) == 2
    jobs = client_db.get(f"/brains/{b['id']}/ingest-jobs").json()
    assert len([j for j in jobs if j["kind"] == "analyze"]) == 2


def test_single_file_batch_behaves_like_before(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])
    b = client_db.post("/brains", json={"name": "B"}).json()
    r = _post_sources(client_db, b["id"], [("notes.txt", b"Alice joined Acme in 2020.")], review=False)
    assert r.status_code == 202
    assert len(r.json()["job_ids"]) == 1
    job = client_db.get(f"/ingest-jobs/{r.json()['job_ids'][0]}").json()
    assert job["status"] == "done"
    assert job["result"]["committed"] is True


def test_batch_context_and_per_file_description_reach_job_input(client_db):
    import uuid
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    from stoa.models import IngestJob
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])
    b = client_db.post("/brains", json={"name": "B"}).json()
    r = _post_sources(client_db, b["id"],
                      [("a.txt", b"Alice."), ("b.txt", b"Bob.")],
                      descriptions=["", "Bob bio"], batch_context="Team docs", review=True)
    assert r.status_code == 202
    job_ids = [uuid.UUID(j) for j in r.json()["job_ids"]]
    factory = client_db._stoa_session_factory
    with factory() as s:
        inputs = {str(jid): s.get(IngestJob, jid).job_input for jid in job_ids}
    by_name = {ji["filename"]: ji for ji in inputs.values()}
    assert by_name["a.txt"]["context_note"] == "Team docs"
    assert by_name["a.txt"]["description"] == ""
    assert by_name["b.txt"]["context_note"] == "Team docs\n\nBob bio"
    assert by_name["b.txt"]["description"] == "Bob bio"


# NOTE: with Starlette's TestClient, BackgroundTasks run synchronously AFTER the response is
# returned but BEFORE client.post(...) returns to the caller. So by the time a test can poll
# the job, it is already in a terminal state (done/error) — intermediate "running" progress is
# NOT observable over HTTP (that path is covered by test_progress_reporter.py and the reconcile
# step test). Here we assert the dispatch + terminal-state contract.

def test_ingest_uploads_and_commits(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    # inject a FakeLLM scripted with extraction JSON
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])

    b = client_db.post("/brains", json={"name": "B"}).json()
    r = _post_sources(client_db, b["id"], [("notes.txt", b"Alice joined Acme in 2020.")],
                      descriptions=["company notes"], denoise=False, review=False)
    assert r.status_code == 202
    job_id = r.json()["job_ids"][0]

    job = client_db.get(f"/ingest-jobs/{job_id}")
    assert job.status_code == 200
    body = job.json()
    assert body["status"] == "done"
    assert body["kind"] == "analyze"
    result = body["result"]
    assert result["committed"] is True
    assert result["new_entities"] == 1
    assert result["new_claims"] == 1


def test_analyze_persists_job_input_for_retry(client_db):
    """Uploading a doc persists job_input (raw-bytes key + params + source_id) so a retry
    needs no re-upload — even though the Source row rolls back on a mid-pipeline failure."""
    import uuid
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    from stoa.models import IngestJob
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])

    b = client_db.post("/brains", json={"name": "B"}).json()
    r = _post_sources(client_db, b["id"], [("notes.txt", b"Alice joined Acme in 2020.")],
                      descriptions=["company notes"], batch_context="", denoise=False, review=True)
    assert r.status_code == 202
    job_id = uuid.UUID(r.json()["job_ids"][0])

    factory = client_db._stoa_session_factory
    with factory() as s:
        job = s.get(IngestJob, job_id)
        ji = job.job_input
        assert job.max_attempts == 3   # persisted from settings.ingest_max_attempts (default 3)
    assert ji is not None
    assert "raw_key" in ji and ji["raw_key"]
    assert ji["source_id"]
    assert ji["filename"] == "notes.txt"
    assert ji["mode"] == "review"
    assert ji["context_note"] == "company notes"
    assert ji["description"] == "company notes"
    assert ji["denoise"] is False
    assert ji["brain_id"] == b["id"]
    # the raw bytes were stored under a key whose shape matches the pipeline's scheme — a
    # retry can re-read them without re-upload. (Asserting key SHAPE, not retrieval through a
    # freshly-constructed storage, since client_db may not override storage to the same root.)
    assert ji["raw_key"].startswith(f"brains/{b['id']}/raw/")
    assert ji["source_id"] in ji["raw_key"]


def test_ingest_into_missing_brain_returns_404(client_db):
    # well-formed but unknown brain id -> clean 404 synchronously, no job dispatched
    missing = "11111111-1111-1111-1111-111111111111"
    r = _post_sources(client_db, missing, [("notes.txt", b"x")],
                      descriptions=["n"], denoise=False, review=False)
    assert r.status_code == 404


def test_ingest_unparseable_extraction_becomes_job_error(client_db):
    # default FakeLLM returns "" → ExtractionError → job ends status=error with the same
    # user-facing message the old synchronous 422 carried.
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[""])
    b = client_db.post("/brains", json={"name": "B"}).json()
    r = _post_sources(client_db, b["id"], [("notes.txt", b"some text")],
                      descriptions=["n"], denoise=False, review=False)
    assert r.status_code == 202
    job_id = r.json()["job_ids"][0]

    job = client_db.get(f"/ingest-jobs/{job_id}").json()
    assert job["status"] == "error"
    assert job["result"] is None
    assert "extract" in job["error_detail"].lower()


def test_ingest_review_mode_stages_then_commit_job(client_db):
    # review=true → analyze job stops at staging (committed False); then commit job embeds.
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])

    b = client_db.post("/brains", json={"name": "B"}).json()
    r = _post_sources(client_db, b["id"], [("notes.txt", b"Alice joined Acme in 2020.")],
                      descriptions=["n"], denoise=False, review=True)
    assert r.status_code == 202
    analyze = client_db.get(f"/ingest-jobs/{r.json()['job_ids'][0]}").json()
    assert analyze["status"] == "done"
    assert analyze["result"]["committed"] is False
    source_id = analyze["result"]["source_id"]

    # the staged plan is retrievable for review
    review = client_db.get(f"/sources/{source_id}/review")
    assert review.status_code == 200

    # approve → commit job runs the embeddings and commits
    c = client_db.post(f"/sources/{source_id}/commit", json={})
    assert c.status_code == 202
    commit_job = client_db.get(f"/ingest-jobs/{c.json()['job_id']}").json()
    assert commit_job["status"] == "done"
    assert commit_job["kind"] == "commit"
    assert commit_job["result"]["committed"] is True


def test_get_unknown_ingest_job_returns_404(client_db):
    assert client_db.get("/ingest-jobs/not-a-uuid").status_code == 404
    assert client_db.get("/ingest-jobs/11111111-1111-1111-1111-111111111111").status_code == 404


def _seed_node_with_embedding(client_db, brain_id, name, embed_text):
    """Insert an existing node whose embedding == FakeLLM().embed(embed_text), so a review-mode
    ingest that embeds the same text yields a distance-0 merge candidate."""
    import uuid as _uuid
    from stoa.models import Node
    from stoa.providers.llm import FakeLLM
    factory = client_db._stoa_session_factory
    s = factory()
    node = Node(brain_id=_uuid.UUID(brain_id), name=name, type="person",
                embedding=FakeLLM(responses=[]).embed(embed_text))
    s.add(node); s.commit()
    nid = str(node.id); s.close()
    return nid


def test_review_plan_includes_candidates_and_confidence(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])

    b = client_db.post("/brains", json={"name": "B"}).json()
    # existing node embedded with the SAME text reconcile will embed for "Alice"/"Eng" → dist 0
    target_id = _seed_node_with_embedding(client_db, b["id"], "Alice Smith", "Alice Eng")

    r = _post_sources(client_db, b["id"], [("notes.txt", b"Alice joined Acme in 2020.")],
                      descriptions=["n"], denoise=False, review=True)
    source_id = client_db.get(f"/ingest-jobs/{r.json()['job_ids'][0]}").json()["result"]["source_id"]

    review = client_db.get(f"/sources/{source_id}/review").json()
    alice = next(e for g in review["groups"].values() for e in g if e["name"] == "Alice")
    assert alice["candidates"], "expected a vector merge candidate"
    cand = alice["candidates"][0]
    assert cand["node_id"] == target_id
    assert cand["name"] == "Alice Smith"
    assert cand["confidence"] == 100        # distance 0 → 100%
    assert alice["suggested"] is True        # within auto-accept → pre-selected


def test_review_plan_reports_merges_suggested_count(client_db):
    # The summary card needs a top-level count of entities arriving pre-selected to merge
    # (suggested == within auto-accept). One seeded look-alike → exactly one suggested merge.
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])

    b = client_db.post("/brains", json={"name": "B"}).json()
    _seed_node_with_embedding(client_db, b["id"], "Alice Smith", "Alice Eng")

    r = _post_sources(client_db, b["id"], [("notes.txt", b"Alice joined Acme in 2020.")],
                      descriptions=["n"], denoise=False, review=True)
    source_id = client_db.get(f"/ingest-jobs/{r.json()['job_ids'][0]}").json()["result"]["source_id"]

    review = client_db.get(f"/sources/{source_id}/review").json()
    assert review["merges_suggested"] == 1


def test_review_preview_is_honest_when_sibling_created_the_entity(client_db):
    # Part C — the badge must stop lying. Stage "Alice" as NEW in an empty brain, then a
    # sibling creates an "Alice" node; re-opening the review must report Alice as an UPDATE
    # (is_new False, new_entities count drops), re-resolved live against the graph on open.
    import uuid as _uuid
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    from stoa.models import Node
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])

    b = client_db.post("/brains", json={"name": "B"}).json()
    r = _post_sources(client_db, b["id"], [("notes.txt", b"Alice joined Acme in 2020.")],
                      descriptions=["n"], denoise=False, review=True)
    source_id = client_db.get(f"/ingest-jobs/{r.json()['job_ids'][0]}").json()["result"]["source_id"]

    # Analyze-time preview: Alice is NEW (empty brain).
    before = client_db.get(f"/sources/{source_id}/review").json()
    alice_before = next(e for g in before["groups"].values() for e in g if e["name"] == "Alice")
    assert alice_before["is_new"] is True
    assert before["new_entities"] == 1

    # A sibling file creates the Alice node.
    factory = client_db._stoa_session_factory
    s = factory(); s.add(Node(brain_id=_uuid.UUID(b["id"]), name="Alice", type="person")); s.commit(); s.close()

    # Re-open the review: now honest — Alice shown as an update, new count drops to 0.
    after = client_db.get(f"/sources/{source_id}/review").json()
    alice_after = next(e for g in after["groups"].values() for e in g if e["name"] == "Alice")
    assert alice_after["is_new"] is False
    assert after["new_entities"] == 0
    assert after["updated_entities"] == 1


def test_commit_honors_merges_payload(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])

    b = client_db.post("/brains", json={"name": "B"}).json()
    target_id = _seed_node_with_embedding(client_db, b["id"], "Alice Smith", "Alice Eng")
    r = _post_sources(client_db, b["id"], [("notes.txt", b"Alice joined Acme in 2020.")],
                      descriptions=["n"], denoise=False, review=True)
    source_id = client_db.get(f"/ingest-jobs/{r.json()['job_ids'][0]}").json()["result"]["source_id"]

    # approve, merging "Alice" into the existing "Alice Smith" node
    c = client_db.post(f"/sources/{source_id}/commit", json={"merges": {"Alice": target_id}})
    assert c.status_code == 202
    commit_job = client_db.get(f"/ingest-jobs/{c.json()['job_id']}").json()
    assert commit_job["status"] == "done"

    # only the pre-existing node remains (no duplicate "Alice"); alias learned
    import uuid as _uuid
    from stoa.models import Node
    s = client_db._stoa_session_factory()
    nodes = s.query(Node).filter_by(brain_id=_uuid.UUID(b["id"])).all()
    assert len(nodes) == 1
    assert "alice" in (nodes[0].aliases or [])
    s.close()


def test_list_ingest_jobs_for_brain(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])
    b = client_db.post("/brains", json={"name": "B"}).json()
    _post_sources(client_db, b["id"], [("a.txt", b"Alice joined Acme.")],
                  denoise=False, review=False)
    resp = client_db.get(f"/brains/{b['id']}/ingest-jobs")
    assert resp.status_code == 200
    jobs = resp.json()
    assert isinstance(jobs, list) and len(jobs) >= 1
    assert "is_retryable" in jobs[0]


def test_list_ingest_jobs_missing_brain_404(client_db):
    assert client_db.get("/brains/11111111-1111-1111-1111-111111111111/ingest-jobs").status_code == 404


def test_retry_endpoint_resets_failed_job(client_db):
    import uuid
    from stoa.models import IngestJob
    b = client_db.post("/brains", json={"name": "B"}).json()
    factory = client_db._stoa_session_factory
    with factory() as s:
        job = IngestJob(brain_id=uuid.UUID(b["id"]), kind="analyze", status="error",
                        attempts=3, error_detail="boom",
                        job_input={"raw_key": "brains/x/raw/y/a.txt", "source_id": str(uuid.uuid4()),
                                   "brain_id": b["id"], "filename": "a.txt",
                                   "context_note": "", "denoise": False, "mode": "review"})
        s.add(job); s.commit(); jid = str(job.id)
    # The endpoint sets status=pending / attempts=0 / error_detail=None SYNCHRONOUSLY before
    # dispatching the background task, and returns that reset state in the response body. The
    # task (run_analyze_job) reads storage.get(raw_key) lazily INSIDE the task; with no bytes at
    # the seeded key it will fail, but only AFTER the response is captured — so we assert the
    # response body (the synchronous reset contract), not the post-task DB row.
    resp = client_db.post(f"/ingest-jobs/{jid}/retry")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "pending"
    assert body["error_detail"] is None


def test_retry_endpoint_409_when_not_retryable(client_db):
    import uuid
    from stoa.models import IngestJob
    b = client_db.post("/brains", json={"name": "B"}).json()
    with client_db._stoa_session_factory() as s:
        job = IngestJob(brain_id=uuid.UUID(b["id"]), kind="analyze", status="running")
        s.add(job); s.commit(); jid = str(job.id)
    assert client_db.post(f"/ingest-jobs/{jid}/retry").status_code == 409


def test_retry_endpoint_404_unknown_job(client_db):
    assert client_db.post("/ingest-jobs/11111111-1111-1111-1111-111111111111/retry").status_code == 404


def test_retry_endpoint_409_when_no_job_input(client_db):
    import uuid
    from stoa.models import IngestJob
    b = client_db.post("/brains", json={"name": "B"}).json()
    with client_db._stoa_session_factory() as s:
        job = IngestJob(brain_id=uuid.UUID(b["id"]), kind="analyze", status="error",
                        error_detail="boom", job_input=None)
        s.add(job); s.commit(); jid = str(job.id)
    resp = client_db.post(f"/ingest-jobs/{jid}/retry")
    assert resp.status_code == 409


def test_retry_with_missing_raw_bytes_marks_calm_error(client_db):
    """If the raw bytes are gone, the retried analyze task surfaces a calm error, not a crash."""
    import uuid
    from stoa.models import IngestJob
    b = client_db.post("/brains", json={"name": "B"}).json()
    with client_db._stoa_session_factory() as s:
        job = IngestJob(brain_id=uuid.UUID(b["id"]), kind="analyze", status="error",
                        attempts=3, error_detail="boom",
                        job_input={"raw_key": "brains/missing/raw/none/gone.txt",
                                   "source_id": str(uuid.uuid4()), "brain_id": b["id"],
                                   "filename": "gone.txt", "context_note": "",
                                   "denoise": False, "mode": "review"})
        s.add(job); s.commit(); jid = str(job.id)
    # The TestClient runs the background task synchronously after the response; the task's
    # storage.get(raw_key) raises KeyError → closure marks the job a calm error.
    resp = client_db.post(f"/ingest-jobs/{jid}/retry")
    assert resp.status_code == 200            # synchronous reset succeeded
    with client_db._stoa_session_factory() as s:
        job = s.get(IngestJob, uuid.UUID(jid))
    assert job.status == "error"
    assert "re-upload" in (job.error_detail or "").lower()   # matches the closure's message


def test_job_out_includes_title_from_filename(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])
    b = client_db.post("/brains", json={"name": "B"}).json()
    _post_sources(client_db, b["id"], [("meeting.txt", b"Alice joined Acme.")],
                  denoise=False, review=False)
    jobs = client_db.get(f"/brains/{b['id']}/ingest-jobs").json()
    assert jobs[0]["title"] == "meeting.txt"


def test_job_out_review_flag_reflects_dispatch_mode(client_db):
    """The activity panel needs review-vs-auto to pick the right stage checklist for an analyze
    job; it's derived from the persisted job_input["mode"]."""
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])
    b = client_db.post("/brains", json={"name": "B"}).json()
    _post_sources(client_db, b["id"], [("rev.txt", b"Alice joined Acme.")], denoise=False, review=True)
    _post_sources(client_db, b["id"], [("auto.txt", b"Bob joined Beta.")], denoise=False, review=False)
    jobs = {j["title"]: j for j in client_db.get(f"/brains/{b['id']}/ingest-jobs").json()}
    assert jobs["rev.txt"]["review"] is True
    assert jobs["auto.txt"]["review"] is False


def test_clear_finished_jobs(client_db):
    import uuid
    from stoa.models import IngestJob
    b = client_db.post("/brains", json={"name": "B"}).json()
    with client_db._stoa_session_factory() as s:
        s.add(IngestJob(brain_id=uuid.UUID(b["id"]), kind="analyze", status="done",
                        result={"source_id": str(uuid.uuid4()), "committed": True, "new_entities": 0,
                                "updated_entities": 0, "new_claims": 0, "contradictions": 0, "pages_written": 0}))
        s.add(IngestJob(brain_id=uuid.UUID(b["id"]), kind="analyze", status="error", error_detail="boom"))
        s.commit()
    resp = client_db.post(f"/brains/{b['id']}/ingest-jobs/clear")
    assert resp.status_code == 200
    assert resp.json()["cleared"] == 2   # done AND error both cleared
    remaining = client_db.get(f"/brains/{b['id']}/ingest-jobs").json()
    assert remaining == []                # nothing terminal left


def test_clear_finished_keeps_in_flight_jobs(client_db):
    import uuid
    from stoa.models import IngestJob
    b = client_db.post("/brains", json={"name": "B"}).json()
    with client_db._stoa_session_factory() as s:
        s.add(IngestJob(brain_id=uuid.UUID(b["id"]), kind="analyze", status="running"))
        s.add(IngestJob(brain_id=uuid.UUID(b["id"]), kind="analyze", status="done",
                        result={"source_id": str(uuid.uuid4()), "committed": True, "new_entities": 0,
                                "updated_entities": 0, "new_claims": 0, "contradictions": 0, "pages_written": 0}))
        s.commit()
    resp = client_db.post(f"/brains/{b['id']}/ingest-jobs/clear")
    assert resp.json()["cleared"] == 1
    remaining = client_db.get(f"/brains/{b['id']}/ingest-jobs").json()
    assert len(remaining) == 1 and remaining[0]["status"] == "running"


def test_clear_finished_jobs_missing_brain_404(client_db):
    assert client_db.post("/brains/11111111-1111-1111-1111-111111111111/ingest-jobs/clear").status_code == 404


def test_awaiting_review_lists_staged_sources(client_db):
    import uuid
    from stoa.models import Source
    b = client_db.post("/brains", json={"name": "B"}).json()
    with client_db._stoa_session_factory() as s:
        s.add(Source(id=uuid.uuid4(), brain_id=uuid.UUID(b["id"]), title="staged.txt",
                     storage_uri="x", status="review", staged_plan={"plan": {}, "chunks": []}))
        s.add(Source(id=uuid.uuid4(), brain_id=uuid.UUID(b["id"]), title="done.txt",
                     storage_uri="y", status="ingested"))
        s.commit()
    resp = client_db.get(f"/brains/{b['id']}/awaiting-review")
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 1
    assert items[0]["title"] == "staged.txt"
    assert "source_id" in items[0]


def test_awaiting_review_missing_brain_404(client_db):
    assert client_db.get("/brains/11111111-1111-1111-1111-111111111111/awaiting-review").status_code == 404


def test_review_returns_description_and_commit_can_override_it(client_db):
    import uuid
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    from stoa.models import Source
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(
        responses=[_describe_json("Auto description."), _extraction_json()])
    b = client_db.post("/brains", json={"name": "B"}).json()
    r = _post_sources(client_db, b["id"], [("notes.txt", b"Alice joined Acme in 2020.")],
                      descriptions=[""], review=True)
    source_id = client_db.get(f"/ingest-jobs/{r.json()['job_ids'][0]}").json()["result"]["source_id"]

    review = client_db.get(f"/sources/{source_id}/review").json()
    assert review["description"] == "Auto description."

    c = client_db.post(f"/sources/{source_id}/commit", json={"description": "Edited summary"})
    assert c.status_code == 202
    # the commit job runs synchronously under TestClient; verify the stored description
    with client_db._stoa_session_factory() as s:
        assert s.get(Source, uuid.UUID(source_id)).description == "Edited summary"


def test_review_returns_genre(client_db):
    # The review card surfaces the inferred genre READ-ONLY (transparency signal): the
    # DESCRIBE stage infers a genre, it lands on Source.content_type, and the review wire
    # contract exposes it as `genre`.
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(
        responses=[_describe_json("Auto description.", genre="transcript"), _extraction_json()])
    b = client_db.post("/brains", json={"name": "B"}).json()
    r = _post_sources(client_db, b["id"], [("notes.txt", b"Alice joined Acme in 2020.")],
                      descriptions=[""], review=True)
    source_id = client_db.get(f"/ingest-jobs/{r.json()['job_ids'][0]}").json()["result"]["source_id"]

    review = client_db.get(f"/sources/{source_id}/review").json()
    assert review["genre"] == "transcript"


def test_unsupported_file_type_fails_fast_with_named_message(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])
    b = client_db.post("/brains", json={"name": "B"}).json()
    r = _post_sources(client_db, b["id"], [("deck.key", b"whatever")], review=False)
    assert r.status_code == 202
    job = client_db.get(f"/ingest-jobs/{r.json()['job_ids'][0]}").json()
    assert job["status"] == "error"
    assert ".key" in job["error_detail"]
    assert "PowerPoint" in job["error_detail"]


def test_unsupported_file_type_job_is_not_retryable(client_db):
    from stoa.api import deps
    from stoa.providers.llm import FakeLLM
    client_db._stoa_app.dependency_overrides[deps.get_llm_dep] = lambda: FakeLLM(responses=[_extraction_json()])
    b = client_db.post("/brains", json={"name": "B"}).json()
    r = _post_sources(client_db, b["id"], [("deck.key", b"whatever")], review=False)
    job = client_db.get(f"/ingest-jobs/{r.json()['job_ids'][0]}").json()
    assert job["status"] == "error"
    assert job["is_retryable"] is False   # no raw_key → can't be resumed
