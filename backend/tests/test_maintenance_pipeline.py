import math
import uuid as _uuid

from stoa.maintenance.pipeline import run_lint, run_prune
from stoa.repository import create_brain
from stoa.models import Node, Claim, Page, Edge, MaintenanceJob, Event

EMBED_DIM = 1024  # matches the pgvector column + FakeLLM default size


def _unit_e0() -> list[float]:
    v = [0.0] * EMBED_DIM
    v[0] = 1.0
    return v


def _vec_at_distance(d: float) -> list[float]:
    cos = 1.0 - d
    sin = math.sqrt(max(0.0, 1.0 - cos * cos))
    v = [0.0] * EMBED_DIM
    v[0], v[1] = cos, sin
    return v


def _approve_all(_res): return True


def test_run_lint_records_job_and_returns_report(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    old = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="active"); db_session.add(old); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=n.id, text="joined 2020", status="active", contradicts=old.id))
    db_session.flush()

    report = run_lint(db_session, b.id)
    assert any(f.kind == "contradiction" for f in report.findings)
    # a lint job + event recorded
    assert db_session.query(MaintenanceJob).filter_by(brain_id=b.id, kind="lint").count() == 1
    assert db_session.query(Event).filter_by(brain_id=b.id, kind="lint").count() == 1


def test_run_prune_supersedes_contradicted_claim(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    old = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="active"); db_session.add(old); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=n.id, text="joined 2020", status="active", contradicts=old.id))
    db_session.flush()

    result = run_prune(db_session, b.id, approve=_approve_all)
    assert result.summary()["applied"] >= 1
    db_session.refresh(old)
    assert old.status == "superseded"     # the older contradicted claim was superseded
    assert old.superseded_at is not None            # BUG FIX: maintenance path must stamp it
    # target_id of the contradiction finding is the NEWER claim → the link points at it
    newer = db_session.query(Claim).filter_by(brain_id=b.id, text="joined 2020").one()
    assert old.superseded_by == newer.id
    assert db_session.query(MaintenanceJob).filter_by(brain_id=b.id, kind="prune").count() == 1


def test_run_prune_deletes_orphan_page(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    p = Page(brain_id=b.id, path="entities/lonely.md", kind="entity", body="x"); db_session.add(p); db_session.flush()
    pid = p.id
    run_prune(db_session, b.id, approve=_approve_all)
    assert db_session.get(Page, pid) is None


def test_run_prune_respects_go_no_go(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    p = Page(brain_id=b.id, path="entities/lonely.md", kind="entity", body="x"); db_session.add(p); db_session.flush()
    pid = p.id
    # reject everything -> nothing applied, page remains
    result = run_prune(db_session, b.id, approve=lambda r: False)
    assert result.summary()["applied"] == 0
    assert db_session.get(Page, pid) is not None


def test_run_prune_reports_deleted_page_paths(db_session):
    from stoa.models import Page
    from stoa.maintenance.pipeline import run_prune
    from stoa.repository import create_brain

    b = create_brain(db_session, name="B"); db_session.flush()
    # an orphan page (no inbound links, not a structural page) is a prune target
    db_session.add(Page(brain_id=b.id, path="entities/ghost.md", kind="entity",
                        body="# Ghost\n")); db_session.flush()
    result = run_prune(db_session, b.id, approve=lambda _r: True)
    assert "entities/ghost.md" in result.deleted_page_paths


def test_run_prune_merges_duplicate_node(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    survivor = Node(brain_id=b.id, name="Acme", type="org"); db_session.add(survivor)
    dup = Node(brain_id=b.id, name="acme", type="org")
    other = Node(brain_id=b.id, name="Bob", type="person")
    db_session.add_all([dup, other]); db_session.flush()
    # a claim on the dup should be repointed to the survivor
    db_session.add(Claim(brain_id=b.id, node_id=dup.id, text="is a company", status="active"))
    # an edge from the dup should also be repointed to the survivor
    db_session.add(Edge(brain_id=b.id, src_node_id=dup.id, dst_node_id=other.id, relation="employs"))
    db_session.flush()
    dup_id, survivor_id, other_id = dup.id, survivor.id, other.id

    run_prune(db_session, b.id, approve=_approve_all)
    assert db_session.get(Node, dup_id) is None
    remaining = db_session.query(Claim).filter_by(brain_id=b.id).all()
    assert all(c.node_id == survivor_id for c in remaining)
    # the edge's src was repointed from the dup to the survivor
    edges = db_session.query(Edge).filter_by(brain_id=b.id).all()
    assert len(edges) == 1
    assert edges[0].src_node_id == survivor_id and edges[0].dst_node_id == other_id


def test_run_prune_merges_vector_dup_only_when_approved(db_session):
    # A vector near-dup pair (different names, near-identical embeddings) surfaces through lint()
    # as a merge_node finding; run_prune applies the merge ONLY when the approve gate says yes.
    b = create_brain(db_session, name="B"); db_session.flush()
    bob = Node(brain_id=b.id, name="Bob", type="person", embedding=_unit_e0())
    robert = Node(brain_id=b.id, name="Robert", type="person", embedding=_vec_at_distance(0.02))
    db_session.add_all([bob, robert]); db_session.flush()
    bob_id, robert_id = bob.id, robert.id
    # deterministic survivor/dup by string-uuid order (matches _vector_duplicate_nodes)
    survivor_id, dup_id = (bob_id, robert_id) if str(bob_id) < str(robert_id) else (robert_id, bob_id)

    # go/no-go: reject everything first → both nodes remain (nothing auto-merges)
    result = run_prune(db_session, b.id, approve=lambda _r: False)
    assert result.summary()["applied"] == 0
    assert db_session.get(Node, dup_id) is not None
    assert db_session.get(Node, survivor_id) is not None

    # approve → the merge is applied (dup deleted, survivor kept) via the merge_node path
    result = run_prune(db_session, b.id, approve=_approve_all)
    assert any(r.finding.kind == "duplicate_node" for r in result.applied)
    assert db_session.get(Node, dup_id) is None
    assert db_session.get(Node, survivor_id) is not None


def test_run_prune_never_auto_applies_stale_claim(db_session):
    # A stale_claim is report-only (action "none") — it is NEVER applied, even with approve-all.
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    sup = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="superseded")
    db_session.add(sup); db_session.flush()
    sup_id = sup.id

    result = run_prune(db_session, b.id, approve=_approve_all)
    # the stale_claim finding is present but landed in skipped (action "none"), never applied
    assert any(f.kind == "stale_claim" for f in result.findings)
    assert not any(r.finding.kind == "stale_claim" for r in result.applied)
    assert any(r.finding.kind == "stale_claim" for r in result.skipped)
    db_session.refresh(sup)
    assert sup.status == "superseded"  # untouched by prune


def test_prune_records_curate_events_with_actor(db_session):
    actor = _uuid.uuid4()
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    old = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="active"); db_session.add(old); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=n.id, text="joined 2020", status="active", contradicts=old.id))
    p = Page(brain_id=b.id, path="entities/lonely.md", kind="entity", body="x"); db_session.add(p); db_session.flush()
    run_prune(db_session, b.id, approve=lambda r: True, actor_id=actor)
    curate = db_session.query(Event).filter_by(brain_id=b.id, kind="curate").all()
    # one curate event per applied destructive decision (supersede + delete_page here)
    assert len(curate) >= 2
    assert all(e.actor_id == actor for e in curate)
    assert any("supersed" in e.summary.lower() for e in curate)
    assert any("delete" in e.summary.lower() or "orphan" in e.summary.lower() for e in curate)


def test_prune_records_curate_event_on_merge_with_actor(db_session):
    # merge_node is a destructive edit → it must land an auditable curate event carrying the actor.
    actor = _uuid.uuid4()
    b = create_brain(db_session, name="B"); db_session.flush()
    survivor = Node(brain_id=b.id, name="Acme", type="org"); db_session.add(survivor)
    dup = Node(brain_id=b.id, name="acme", type="org")
    db_session.add_all([dup]); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=dup.id, text="is a company", status="active"))
    db_session.flush()
    run_prune(db_session, b.id, approve=_approve_all, actor_id=actor)
    merge_events = [e for e in db_session.query(Event).filter_by(brain_id=b.id, kind="curate").all()
                    if "merg" in e.summary.lower()]
    assert len(merge_events) >= 1
    assert all(e.actor_id == actor for e in merge_events)


def test_prune_none_mode_actor_is_null(db_session):
    # Additive + inert: default actor_id=None (none-mode) → curate events carry a NULL actor.
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    old = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="active"); db_session.add(old); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=n.id, text="joined 2020", status="active", contradicts=old.id))
    db_session.flush()
    run_prune(db_session, b.id, approve=_approve_all)   # no actor_id → None
    curate = db_session.query(Event).filter_by(brain_id=b.id, kind="curate").all()
    assert curate and all(e.actor_id is None for e in curate)
