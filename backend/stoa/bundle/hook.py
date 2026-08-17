"""Best-effort write-through wrappers used by the runner/CLI/maintenance hooks. A bundle write
must NEVER fail the operation that triggered it — on failure we log a `bundle`-kind Event and
move on; export_full reconciles later."""
from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from stoa.bundle.export import write_through
from stoa.events import record_event
from stoa.log_safety import _safe_log_summary
from stoa.providers.storage import StorageProvider


def write_through_safe(session: Session, storage: StorageProvider, brain_id: uuid.UUID, *, embedding_model_id: str,
                       pages: str = "touched", touched_node_ids=None, deleted_slugs=()) -> None:
    try:
        write_through(session, storage, brain_id, embedding_model_id=embedding_model_id,
                      pages=pages, touched_node_ids=touched_node_ids, deleted_slugs=deleted_slugs)
    except Exception as exc:  # noqa: BLE001 — bundle I/O must never break the triggering op
        # Sanitize the exception text: it's server-controlled today, but a future storage backend's
        # error could echo a user-supplied path/key with control chars into this shared get_log sink
        # (every Event summary that renders via get_log is stripped; defensive, all-sinks).
        record_event(session, brain_id=brain_id, kind="bundle",
                     summary=_safe_log_summary(
                         f"bundle write-through failed: {type(exc).__name__}: {exc}"))
