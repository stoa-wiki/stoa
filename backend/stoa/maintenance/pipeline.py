from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

from stoa.events import record_event
from stoa.maintenance.detect import lint
from stoa.maintenance.resolve import apply_resolution, plan_resolutions
from stoa.maintenance.schemas import LintReport, PruneResult, Resolution
from stoa.models import MaintenanceJob, Page


def run_lint(session: Session, brain_id: uuid.UUID,
             actor_id: uuid.UUID | None = None) -> LintReport:
    """Read-only: detect findings, record a lint MaintenanceJob + Event, return the report.
    `actor_id` (server-derived by the route; None in none-mode / for legacy callers) stamps WHO
    ran the lint on the brain-scoped Event — inert/byte-identical when None."""
    report = lint(session, brain_id)
    session.add(MaintenanceJob(brain_id=brain_id, kind="lint", mode="auto", status="done",
                              findings=report.model_dump()))
    record_event(session, brain_id=brain_id, kind="lint", actor_id=actor_id,
                 summary=f"Lint: {len(report.findings)} findings "
                         f"({report.count_by_kind()})")
    session.flush()
    return report


def run_prune(session: Session, brain_id: uuid.UUID,
              approve: Callable[[Resolution], bool],
              actor_id: uuid.UUID | None = None) -> PruneResult:
    """Detect findings, propose resolutions, apply only the approved ones (go/no-go),
    all within the caller's transaction. OFF by default — only called on explicit request.
    `actor_id` (server-derived by the route; None in none-mode / for legacy callers) flows into
    apply_resolution's per-edit curate Events + the summary prune Event — inert when None."""
    report = lint(session, brain_id)
    proposed = plan_resolutions(report.findings)

    applied: list[Resolution] = []
    skipped: list[Resolution] = []
    deleted_page_paths: list[str] = []
    for res in proposed:
        # Record WHY each resolution lands where it does (E7 per-item outcome reasons):
        #   report-only (action "none") vs go/no-go declined vs applied vs no-op-at-apply.
        if res.action == "none":
            res.note = "report-only"
            skipped.append(res)
            continue
        if not approve(res):
            res.note = "not approved"
            skipped.append(res)
            continue
        # capture the page path BEFORE apply_resolution deletes the row
        if res.action == "delete_page":
            pg = session.get(Page, uuid.UUID(res.finding.target_id))
            if pg is not None:
                deleted_page_paths.append(pg.path)
        changed = apply_resolution(session, res, actor_id=actor_id)
        res.applied = changed
        res.note = "applied" if changed else "no change needed"
        (applied if changed else skipped).append(res)

    result = PruneResult(applied=applied, skipped=skipped, findings=report.findings,
                         deleted_page_paths=deleted_page_paths)
    session.add(MaintenanceJob(brain_id=brain_id, kind="prune", mode="interactive", status="done",
                              findings=report.model_dump(),
                              applied_changes=result.summary()))
    record_event(session, brain_id=brain_id, kind="prune", actor_id=actor_id,
                 summary=f"Prune: applied {len(applied)}, skipped {len(skipped)}")
    session.flush()
    return result
