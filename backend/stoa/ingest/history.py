"""Structured History events for an entity — the single source both the markdown page
(## History) and the GET .../concepts/{id}/history endpoint use, so ordering never diverges.
Only two real kinds exist in the data model: 'add' (a claim/relation was added) and 'supersede'
(a claim was retired). No 'create'/'conflict' — the data doesn't produce them."""
from __future__ import annotations
import uuid
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.orm import Session
from stoa.models import Claim, Edge, Source, Identity

_FLOOR = datetime.min.replace(tzinfo=timezone.utc)


def history_events(session: Session, node_id: uuid.UUID,
                   brain_id: uuid.UUID | None = None) -> list[dict]:
    """Ascending-chronological events (oldest first; tie-break on text) — matches the markdown
    page's ordering. Each: {kind, text, at, source_id, source_title, added_by, superseded_by_text}.
    added_by is {id, name} or None. superseded_by_text is the text of the claim that REPLACED a retired
    one (the Claim.superseded_by link, resolved cheaply off the same node) — None for 'add' events and
    for legacy supersedes with no link. The API endpoint may reverse for newest-first display.

    `brain_id` (optional, defense-in-depth): when provided, the Source lookup is filtered on it too,
    so a hypothetical cross-brain reference can never surface a foreign source title/uploader. The
    default (None) preserves the FK-only behavior for backward-compatible callers."""
    claims = session.execute(select(Claim).where(Claim.node_id == node_id)).scalars().all()
    edges = session.execute(select(Edge).where(Edge.src_node_id == node_id)).scalars().all()
    if not claims and not edges:
        return []
    # Cheap in-memory index of THIS node's claims so a supersede row can name the claim that replaced
    # it (Claim.superseded_by) with NO extra query — a supersede is a same-node replacement, so the
    # newer claim is already in `claims`. A cross-node/absent link simply resolves to None (renders as
    # before), never a query or a crash.
    by_id = {c.id: c for c in claims}
    src_ids = {c.source_id for c in claims if c.source_id} | {e.source_id for e in edges if e.source_id}
    src_q = select(Source).where(Source.id.in_(src_ids))
    if brain_id is not None:
        src_q = src_q.where(Source.brain_id == brain_id)
    srcs = {s.id: s for s in session.execute(src_q).scalars()} if src_ids else {}
    who_ids = {s.added_by_id for s in srcs.values() if s.added_by_id}
    who = {i.id: i for i in session.execute(select(Identity).where(Identity.id.in_(who_ids))).scalars()} if who_ids else {}

    def _src(source_id):
        s = srcs.get(source_id) if source_id else None
        ab = who.get(s.added_by_id) if s and s.added_by_id else None
        # Privacy: never leak a raw uploader email as the attribution name — fall back to a generic
        # "member" when there's no display_name (a read-only grantee shouldn't see the email).
        name = (getattr(ab, "display_name", None) or "member") if ab else None
        return (str(source_id) if source_id else None,
                (s.title if s else None),
                ({"id": str(ab.id), "name": name} if ab else None))

    # (sort_ts, sort_text, event) — mirror _render_history's tuple sort key
    rows = []
    for c in claims:
        sid, title, ab = _src(c.source_id)
        rows.append((c.created_at, c.text,
                     {"kind": "add", "text": c.text, "at": c.created_at,
                      "source_id": sid, "source_title": title, "added_by": ab,
                      "superseded_by_text": None}))
        if c.status == "superseded":
            sid2, title2, ab2 = _src(c.source_id)
            repl = by_id.get(c.superseded_by) if c.superseded_by else None
            rows.append((c.superseded_at, c.text,
                         {"kind": "supersede", "text": c.text, "at": c.superseded_at,
                          "source_id": sid2, "source_title": title2, "added_by": ab2,
                          "superseded_by_text": (repl.text if repl is not None else None)}))
    for e in edges:
        sid, title, ab = _src(e.source_id)
        rows.append((e.created_at, e.relation,
                     {"kind": "add", "text": e.relation, "at": e.created_at,
                      "source_id": sid, "source_title": title, "added_by": ab,
                      "superseded_by_text": None}))
    rows.sort(key=lambda r: (r[0] or _FLOOR, r[1]))
    return [ev for _, _, ev in rows]
