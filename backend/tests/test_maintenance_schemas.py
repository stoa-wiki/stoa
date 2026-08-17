from stoa.maintenance.schemas import Finding, Resolution, LintReport, PruneResult


def test_finding_and_report():
    f = Finding(kind="orphan_page", target_id="p1", detail="entities/foo.md has no inbound links")
    r = LintReport(findings=[f])
    assert r.findings[0].kind == "orphan_page"
    assert r.count_by_kind()["orphan_page"] == 1


def test_resolution_and_prune_result():
    res = Resolution(finding=Finding(kind="contradiction", target_id="c1", detail="x"),
                     action="supersede_claim", applied=True)
    pr = PruneResult(applied=[res], skipped=[])
    assert pr.applied[0].action == "supersede_claim"
    assert pr.summary()["applied"] == 1


def test_prune_result_findings_defaults_empty():
    pr = PruneResult()
    assert pr.findings == []
