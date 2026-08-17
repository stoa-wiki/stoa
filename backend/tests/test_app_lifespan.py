def test_recover_orphaned_jobs_runs_on_startup(monkeypatch):
    """Entering create_app()'s lifespan runs the recovery sweep once at startup."""
    import stoa.api.app as appmod
    called = {"n": 0}
    monkeypatch.setattr(appmod, "recover_orphaned_jobs",
                        lambda *a, **k: called.__setitem__("n", called["n"] + 1))
    from fastapi.testclient import TestClient
    with TestClient(appmod.create_app()):   # entering the context triggers lifespan startup
        pass
    assert called["n"] >= 1
