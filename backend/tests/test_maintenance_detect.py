import math
from datetime import datetime, timedelta, timezone

from stoa.maintenance.detect import lint, _vector_duplicate_nodes, _stale_claims, _empty_entities
from stoa.repository import create_brain
from stoa.models import Node, Claim, Edge, Page, PageLink

EMBED_DIM = 1024  # local fixture dim; matches the pgvector column + FakeLLM's default size


def _unit_e0() -> list[float]:
    v = [0.0] * EMBED_DIM
    v[0] = 1.0
    return v


def _vec_at_distance(d: float) -> list[float]:
    """A unit vector whose cosine distance to _unit_e0() is exactly d (in span(e0, e1))."""
    cos = 1.0 - d
    sin = math.sqrt(max(0.0, 1.0 - cos * cos))
    v = [0.0] * EMBED_DIM
    v[0], v[1] = cos, sin
    return v


def test_detects_contradiction(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    old = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="active")
    db_session.add(old); db_session.flush()
    new = Claim(brain_id=b.id, node_id=n.id, text="joined 2020", status="active", contradicts=old.id)
    db_session.add(new); db_session.flush()
    report = lint(db_session, b.id)
    assert any(f.kind == "contradiction" for f in report.findings)


def test_detects_orphan_page(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    # a page with no inbound PageLink and not index/overview
    db_session.add(Page(brain_id=b.id, path="entities/lonely.md", kind="entity", body="# Lonely"))
    db_session.flush()
    report = lint(db_session, b.id)
    assert any(f.kind == "orphan_page" for f in report.findings)


def test_detects_duplicate_node(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    db_session.add(Node(brain_id=b.id, name="Acme", type="org"))
    db_session.add(Node(brain_id=b.id, name="acme", type="org"))  # case-variant dup
    db_session.flush()
    report = lint(db_session, b.id)
    assert any(f.kind == "duplicate_node" for f in report.findings)


def test_clean_brain_has_no_findings(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    report = lint(db_session, b.id)
    assert report.findings == []


def test_hub_page_with_outbound_links_is_not_orphan(db_session):
    # A page that links OUT to others (but has no inbound links) is a participating hub,
    # not an orphan — it must not be flagged (and must not be deleted by prune).
    from stoa.repository import create_brain
    from stoa.models import Page, PageLink
    from stoa.maintenance.detect import lint
    b = create_brain(db_session, name="B"); db_session.flush()
    hub = Page(brain_id=b.id, path="entities/alice.md", kind="entity", body="# Alice [[acme]]")
    target = Page(brain_id=b.id, path="entities/acme.md", kind="entity", body="# Acme")
    db_session.add_all([hub, target]); db_session.flush()
    # alice links out to acme (resolved); acme has an inbound link
    db_session.add(PageLink(brain_id=b.id, src_page_id=hub.id, target_path="entities/acme.md",
                            resolved_page_id=target.id))
    db_session.flush()
    orphans = {f.detail for f in lint(db_session, b.id).findings if f.kind == "orphan_page"}
    # neither page is an orphan: alice links out, acme is linked-to
    assert not any("alice" in d for d in orphans)
    assert not any("acme" in d for d in orphans)


# =============================================================================================
# _vector_duplicate_nodes — near-duplicate entities the lowercased-exact-name check misses.
# Embeddings are controlled unit vectors so cosine distances are exact (see helpers above).
# =============================================================================================
MAX_DIST = 0.10  # mirrors the strict conservative default the detector ships with


def test_vector_dup_detects_near_duplicate_different_names_once(db_session):
    # "Bob" / "Robert": different names, near-identical embeddings -> exactly ONE finding
    # (the symmetric pair {Bob, Robert} is deduped, not reported from both sides).
    b = create_brain(db_session, name="B"); db_session.flush()
    bob = Node(brain_id=b.id, name="Bob", type="person", embedding=_unit_e0())
    robert = Node(brain_id=b.id, name="Robert", type="person",
                  embedding=_vec_at_distance(0.02))  # well within MAX_DIST
    db_session.add_all([bob, robert]); db_session.flush()

    findings = _vector_duplicate_nodes(db_session, b.id, max_distance=MAX_DIST)
    assert len(findings) == 1
    f = findings[0]
    assert f.kind == "duplicate_node"
    # deterministic survivor/dup: survivor = lower str(uuid), dup = higher -> idempotent re-runs
    ids = sorted([str(bob.id), str(robert.id)])
    assert f.related_id == ids[0]   # survivor
    assert f.target_id == ids[1]    # dup
    assert "vector-similar" in f.detail

    # idempotent: a second run yields the identical single finding
    again = _vector_duplicate_nodes(db_session, b.id, max_distance=MAX_DIST)
    assert len(again) == 1
    assert again[0].target_id == f.target_id and again[0].related_id == f.related_id


def test_vector_dup_ignores_far_node(db_session):
    # A third node with a FAR embedding is involved in no finding.
    b = create_brain(db_session, name="B"); db_session.flush()
    bob = Node(brain_id=b.id, name="Bob", type="person", embedding=_unit_e0())
    robert = Node(brain_id=b.id, name="Robert", type="person", embedding=_vec_at_distance(0.02))
    faraway = Node(brain_id=b.id, name="Zelda", type="person",
                   embedding=_vec_at_distance(0.9))  # far beyond MAX_DIST
    db_session.add_all([bob, robert, faraway]); db_session.flush()

    findings = _vector_duplicate_nodes(db_session, b.id, max_distance=MAX_DIST)
    assert len(findings) == 1  # only the Bob/Robert pair
    involved = {findings[0].target_id, findings[0].related_id}
    assert str(faraway.id) not in involved


def test_vector_dup_skips_null_embedding(db_session):
    # A node with embedding=None must not crash and must not appear in any finding.
    b = create_brain(db_session, name="B"); db_session.flush()
    novec = Node(brain_id=b.id, name="Ghost", type="person", embedding=None)
    lonely = Node(brain_id=b.id, name="Solo", type="person", embedding=_unit_e0())
    db_session.add_all([novec, lonely]); db_session.flush()

    findings = _vector_duplicate_nodes(db_session, b.id, max_distance=MAX_DIST)
    assert findings == []


def test_vector_dup_does_not_report_exact_name_duplicates(db_session):
    # Same lowercased name is _duplicate_nodes' job; the vector detector must NOT double-report it.
    b = create_brain(db_session, name="B"); db_session.flush()
    a = Node(brain_id=b.id, name="Acme", type="org", embedding=_unit_e0())
    a2 = Node(brain_id=b.id, name="acme", type="org", embedding=_vec_at_distance(0.01))
    db_session.add_all([a, a2]); db_session.flush()

    findings = _vector_duplicate_nodes(db_session, b.id, max_distance=MAX_DIST)
    assert findings == []


# =============================================================================================
# _stale_claims — flag aged/superseded claims for human review (report-only, kind="stale_claim").
# Two disjoint (by status) signals: active-but-aged, and superseded-but-still-present.
# =============================================================================================
STALE_MAX_AGE_DAYS = 365  # mirrors the shipped default (maintenance_stale_claim_max_age_days)


def test_stale_claim_flags_aged_active_claim(db_session):
    # An ACTIVE claim older than max_age_days is flagged as aged-without-refresh.
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    old = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="active")
    db_session.add(old); db_session.flush()
    # Backdate created_at well beyond the age ceiling (created_at is DateTime(timezone=True)).
    old.created_at = datetime.now(timezone.utc) - timedelta(days=STALE_MAX_AGE_DAYS + 30)
    db_session.flush()

    findings = _stale_claims(db_session, b.id, max_age_days=STALE_MAX_AGE_DAYS)
    assert len(findings) == 1
    f = findings[0]
    assert f.kind == "stale_claim"
    assert f.target_id == str(old.id)
    assert "aged" in f.detail


def test_stale_claim_fresh_active_claim_not_flagged(db_session):
    # A freshly-created active claim (created_at ~ now) is NOT flagged.
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    fresh = Claim(brain_id=b.id, node_id=n.id, text="joined 2026", status="active")
    db_session.add(fresh); db_session.flush()
    fresh.created_at = datetime.now(timezone.utc)
    db_session.flush()

    findings = _stale_claims(db_session, b.id, max_age_days=STALE_MAX_AGE_DAYS)
    assert findings == []


def test_stale_claim_flags_superseded_claim(db_session):
    # A superseded-but-still-present claim is flagged for human confirmation, regardless of age.
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    sup = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="superseded")
    db_session.add(sup); db_session.flush()
    sup.created_at = datetime.now(timezone.utc)  # fresh: superseded signal is age-independent
    db_session.flush()

    findings = _stale_claims(db_session, b.id, max_age_days=STALE_MAX_AGE_DAYS)
    assert len(findings) == 1
    f = findings[0]
    assert f.kind == "stale_claim"
    assert f.target_id == str(sup.id)
    assert "superseded" in f.detail


def test_stale_claim_is_report_only(db_session):
    # A stale_claim finding maps to action "none" and apply_resolution mutates nothing.
    from stoa.maintenance.resolve import plan_resolutions, apply_resolution
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    sup = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="superseded")
    db_session.add(sup); db_session.flush()

    findings = _stale_claims(db_session, b.id, max_age_days=STALE_MAX_AGE_DAYS)
    assert len(findings) == 1
    resolutions = plan_resolutions(findings)
    assert len(resolutions) == 1
    assert resolutions[0].action == "none"
    # apply_resolution is a no-op for report-only findings: returns False, no status change.
    changed = apply_resolution(db_session, resolutions[0])
    assert changed is False
    db_session.refresh(sup)
    assert sup.status == "superseded"  # untouched


# =============================================================================================
# _empty_entities — a Node with NO claims AND NO edges: a name that was extracted but never
# accumulated any facts/relationships (a hollow shell). Report-only (kind="empty_entity",
# ACTION_BY_KIND -> "none"). Set-based NOT EXISTS, brain-scoped.
# =============================================================================================
def test_empty_entity_flags_node_with_no_claims_or_edges(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    empty = Node(brain_id=b.id, name="Andy Jassy", type="person")  # no claims, no edges
    db_session.add(empty); db_session.flush()
    findings = _empty_entities(db_session, b.id)
    assert [f.kind for f in findings] == ["empty_entity"]
    assert findings[0].target_id == str(empty.id)
    assert findings[0].subject == "Andy Jassy"


def test_empty_entity_not_flagged_when_it_has_a_claim(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="AWS Bedrock", type="product"); db_session.add(n); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=n.id, text="Bedrock is a managed service",
                         status="active"))
    db_session.flush()
    assert _empty_entities(db_session, b.id) == []


def test_empty_entity_not_flagged_when_it_has_an_edge(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    a = Node(brain_id=b.id, name="A", type="entity")
    c = Node(brain_id=b.id, name="C", type="entity")
    db_session.add_all([a, c]); db_session.flush()
    db_session.add(Edge(brain_id=b.id, src_node_id=a.id, dst_node_id=c.id, relation="related_to"))
    db_session.flush()
    # neither endpoint is "empty" — one participates as edge source, the other as edge target
    assert _empty_entities(db_session, b.id) == []


def test_empty_entity_is_report_only():
    from stoa.maintenance.resolve import ACTION_BY_KIND
    assert ACTION_BY_KIND["empty_entity"] == "none"


# =============================================================================================
# lint() wiring — the two new detectors join the existing four on the on-demand/prune surface,
# behind a fast empty-brain guard, with settings-sourced but per-call overridable thresholds.
# =============================================================================================
def test_lint_includes_vector_dup_and_stale_claim(db_session):
    # A brain with BOTH a vector near-dup pair AND a stale (superseded) claim: lint() must
    # surface both new kinds ALONGSIDE the existing detectors' findings (none of which fire here).
    b = create_brain(db_session, name="B"); db_session.flush()
    bob = Node(brain_id=b.id, name="Bob", type="person", embedding=_unit_e0())
    robert = Node(brain_id=b.id, name="Robert", type="person", embedding=_vec_at_distance(0.02))
    db_session.add_all([bob, robert]); db_session.flush()
    sup = Claim(brain_id=b.id, node_id=bob.id, text="joined 2019", status="superseded")
    db_session.add(sup); db_session.flush()

    report = lint(db_session, b.id, vector_dup_max_distance=MAX_DIST,
                  stale_claim_max_age_days=STALE_MAX_AGE_DAYS)
    kinds = {f.kind for f in report.findings}
    assert "duplicate_node" in kinds
    assert "stale_claim" in kinds
    # exactly one vector-dup finding (Bob/Robert are different names → it's the vector detector,
    # not the exact-name _duplicate_nodes which cannot fire on distinct names)
    vec_dups = [f for f in report.findings
                if f.kind == "duplicate_node" and "vector-similar" in f.detail]
    assert len(vec_dups) == 1
    stale = [f for f in report.findings if f.kind == "stale_claim"]
    assert len(stale) == 1 and stale[0].target_id == str(sup.id)


def test_lint_skips_vector_scan_when_no_embedded_nodes(db_session, monkeypatch):
    # Empty-brain guard: a brain whose nodes have NO embedding must not run the per-node vector
    # scan at all (fast + byte-identical). Spy on _vector_duplicate_nodes to prove it isn't called.
    import stoa.maintenance.detect as detect_mod
    b = create_brain(db_session, name="B"); db_session.flush()
    db_session.add(Node(brain_id=b.id, name="Acme", type="org", embedding=None))
    db_session.flush()

    calls: list = []
    def _spy(*a, **k):
        calls.append((a, k))
        return []
    monkeypatch.setattr(detect_mod, "_vector_duplicate_nodes", _spy)

    report = detect_mod.lint(db_session, b.id, vector_dup_max_distance=MAX_DIST,
                             stale_claim_max_age_days=STALE_MAX_AGE_DAYS)
    assert calls == []  # guard skipped the vector detector entirely — no vector queries issued
    assert not any(f.kind == "duplicate_node" and "vector-similar" in f.detail
                   for f in report.findings)


def test_lint_thresholds_are_overridable(db_session):
    # Prove the thresholds thread through: the shipped default (365d) flags a 400-day-old active
    # claim, but a generous per-call override suppresses it (the param wins over the setting).
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Alice", type="person"); db_session.add(n); db_session.flush()
    aged = Claim(brain_id=b.id, node_id=n.id, text="joined 2019", status="active")
    db_session.add(aged); db_session.flush()
    aged.created_at = datetime.now(timezone.utc) - timedelta(days=400)
    db_session.flush()

    # default path (thresholds sourced from Settings, 365d) flags it
    assert any(f.kind == "stale_claim" for f in lint(db_session, b.id).findings)
    # an explicit generous override does NOT
    relaxed = lint(db_session, b.id, stale_claim_max_age_days=10000)
    assert not any(f.kind == "stale_claim" for f in relaxed.findings)


# =============================================================================================
# lint() de-dup — an empty entity's page (entities/<slug>.md) is ALSO an orphan_page. Surface it
# AS the (calm, report-only) empty_entity, not ALSO as a scary "delete this page" orphan.
# =============================================================================================
def test_lint_dedups_orphan_page_of_empty_entity(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="catalogs", type="entity")  # empty entity (no claims, no edges)
    db_session.add(n); db_session.flush()
    # its wiki page, with no inbound/outbound links -> today it is ALSO an orphan_page
    db_session.add(Page(brain_id=b.id, path="entities/catalogs.md", kind="entity", body="# catalogs"))
    db_session.flush()
    kinds = [f.kind for f in lint(db_session, b.id).findings]
    assert "empty_entity" in kinds
    assert kinds.count("orphan_page") == 0     # the empty entity's page is NOT double-reported


def test_lint_keeps_orphan_page_when_node_not_empty(db_session):
    b = create_brain(db_session, name="B"); db_session.flush()
    n = Node(brain_id=b.id, name="Kept", type="entity"); db_session.add(n); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=n.id, text="a real fact", status="active"))
    # a NON-empty node's unlinked page stays a genuine orphan (deleting it would lose content)
    db_session.add(Page(brain_id=b.id, path="entities/kept.md", kind="entity", body="# Kept"))
    db_session.flush()
    kinds = [f.kind for f in lint(db_session, b.id).findings]
    assert "orphan_page" in kinds and "empty_entity" not in kinds


def test_lint_orphan_dedup_guards_slugify_name_collision(db_session):
    # slugify is NON-injective: two distinct node names can map to the SAME page path — e.g. an
    # EMPTY node "A/B" and a NON-EMPTY node "AB" both slug to "entities/ab.md". Pages carry no
    # node_id (keyed only by (brain_id, path)), so name->slug is the only join. The orphan-dedup
    # must NOT drop the genuine orphan of the non-empty entity just because an empty entity happens
    # to collide on the same slug (dedup never hides a genuine orphan of a non-empty node).
    b = create_brain(db_session, name="B"); db_session.flush()
    empty = Node(brain_id=b.id, name="A/B", type="entity")   # empty: no claims, no edges
    kept = Node(brain_id=b.id, name="AB", type="entity")     # non-empty: has a real active claim
    db_session.add_all([empty, kept]); db_session.flush()
    db_session.add(Claim(brain_id=b.id, node_id=kept.id, text="a real fact", status="active"))
    # the colliding page (slugify("A/B") == slugify("AB") == "ab"), unlinked -> a genuine orphan
    db_session.add(Page(brain_id=b.id, path="entities/ab.md", kind="entity", body="# AB"))
    db_session.flush()
    findings = lint(db_session, b.id).findings
    # the empty entity is still surfaced (calm, report-only) ...
    assert any(f.kind == "empty_entity" and f.subject == "A/B" for f in findings)
    # ... AND the genuine orphan of the NON-empty "AB" is NOT dropped by the collision
    assert any(f.kind == "orphan_page" and f.subject == "entities/ab.md" for f in findings)
