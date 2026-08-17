from stoa.maintenance.schemas import Finding
from stoa.maintenance.resolve import plan_resolutions, ACTION_BY_KIND


def test_maps_each_finding_kind_to_an_action():
    findings = [
        Finding(kind="contradiction", target_id="c1", detail=""),
        Finding(kind="orphan_page", target_id="p1", detail=""),
        Finding(kind="duplicate_node", target_id="n1", related_id="n2", detail=""),
        Finding(kind="dangling_link", target_id="l1", detail=""),
    ]
    res = plan_resolutions(findings)
    by_target = {r.finding.target_id: r.action for r in res}
    assert by_target["c1"] == "supersede_claim"
    assert by_target["p1"] == "delete_page"
    assert by_target["n1"] == "merge_node"
    assert by_target["l1"] == "none"   # report-only this phase


def test_action_table_covers_known_kinds():
    assert ACTION_BY_KIND["contradiction"] == "supersede_claim"
    assert ACTION_BY_KIND["orphan_page"] == "delete_page"
    assert ACTION_BY_KIND["duplicate_node"] == "merge_node"
