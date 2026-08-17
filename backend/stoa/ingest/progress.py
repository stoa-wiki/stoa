"""Progress reporting for the ingestion pipeline.

The pipeline functions (ingest / commit_staged / reanalyze_staged) accept an optional
ProgressReporter. Direct callers (CLI, unit tests) get the no-op NullReporter by default,
so behaviour is unchanged. The background runner passes a DbProgressReporter, which writes
each update to the IngestJob row in its OWN short transaction — crucial, because the
pipeline's long-running session hasn't committed yet, so a polling request on a separate
session would not see progress written on that session.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session, sessionmaker

from stoa.db import session_scope, tenant_scope
from stoa.ingest.stages import Stage
from stoa.models import IngestJob


class ProgressReporter:
    """Interface for reporting ingest progress. Methods are no-ops in the base/Null impl."""

    def stage(self, stage: str, detail: str = "") -> None:
        """Move to a new pipeline stage (resets the sub-step counter)."""

    def step(self, i: int, n: int, detail: str = "") -> None:
        """Report sub-progress within the current stage (e.g. claim i of n)."""

    def error(self, detail: str) -> None:
        """Mark the job failed, with a user-facing message."""

    def checkpoint(self, stage: str, output_key: str | None = None) -> None:
        """Record that `stage` finished, persisting its output storage key (if any).
        Lets a retry resume from after this stage instead of recomputing it."""

    def heartbeat(self) -> None:
        """Liveness ping from the worker actively running this job (recovery sweep uses it)."""


class NullReporter(ProgressReporter):
    """No-op reporter — the default, so direct pipeline callers are unaffected."""


# Stateless, so a single shared instance is safe as a default argument.
NULL_REPORTER = NullReporter()


class DbProgressReporter(ProgressReporter):
    """Writes progress to an IngestJob row, committing each update immediately so a
    separate polling session can observe it mid-run.

    Tenant arming: `ingest_jobs` is an RLS-walled table, so each of the
    reporter's OWN short transactions must be scoped to the job's tenant under tenant-isolating RLS. The
    runner constructs the reporter with the tenant it resolved from the job's brain_id; every
    `_write`/`checkpoint` wraps its session in `db.tenant_scope(session, tenant)`. Default
    tenant=None (self-host) → tenant_scope is a documented no-op → byte-identical single-user."""

    def __init__(self, session_factory: sessionmaker[Session], job_id: uuid.UUID,
                 tenant: "uuid.UUID | None" = None):
        self._factory = session_factory
        self._job_id = job_id
        self._tenant = tenant

    def _write(self, **fields) -> None:
        with session_scope(self._factory) as session, tenant_scope(session, self._tenant):
            job = session.get(IngestJob, self._job_id)
            if job is None:
                return
            for key, value in fields.items():
                setattr(job, key, value)

    def stage(self, stage: str, detail: str = "") -> None:
        # Refresh the heartbeat on every stage transition so "making progress" == "alive":
        # a long-running job won't be falsely reclaimed by the recovery sweep mid-run.
        self._write(status="running", stage=stage, step_i=0, step_n=0, detail=detail,
                    heartbeat_at=datetime.now(timezone.utc))

    def step(self, i: int, n: int, detail: str = "") -> None:
        self._write(step_i=i, step_n=n, detail=detail)

    def error(self, detail: str) -> None:
        self._write(status="error", stage=Stage.ERROR, error_detail=detail)

    def checkpoint(self, stage: str, output_key: str | None = None) -> None:
        with session_scope(self._factory) as session, tenant_scope(session, self._tenant):
            job = session.get(IngestJob, self._job_id)
            if job is None:
                return
            cp = dict(job.checkpoint or {"completed": [], "outputs": {}})
            completed = list(cp.get("completed", []))
            if stage not in completed:
                completed.append(stage)
            outputs = dict(cp.get("outputs", {}))
            if output_key is not None:
                outputs[stage] = output_key
            # Reassign the whole dict (not in-place mutate) so SQLAlchemy marks JSONB dirty.
            job.checkpoint = {"completed": completed, "outputs": outputs}

    def heartbeat(self) -> None:
        self._write(heartbeat_at=datetime.now(timezone.utc))
