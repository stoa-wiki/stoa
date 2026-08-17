from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from stoa.auth.identity import Identity
from stoa.mcp.errors import MCPToolError
from stoa.models import Brain


def owner_row_for(session: Session, ident: Identity):
    """The caller's persisted identity ROW (None ONLY for the none-mode implicit owner). For any
    non-none caller the row MUST resolve — a missing row is fail-closed (mirrors the authorize_brain /
    brains-route derivation, which 401s on this 'red-team CRITICAL' case rather than letting None
    collapse to the implicit owner + the NULL-owner brain set).

    Returning the row (not just its id) lets a caller derive BOTH owner_id (row.id) AND home tenant
    (row.tenant_id) from a SINGLE query, instead of resolving the same identity twice (once for
    owner_id, once for the tenant filter)."""
    if ident.source == "none":
        return None
    from stoa.repository_auth import get_identity_by_subject
    row = get_identity_by_subject(session, ident.subject)
    if row is None:
        raise MCPToolError("Your identity could not be resolved. Re-authenticate and try again.")
    return row


def owner_id_for(session: Session, ident: Identity) -> uuid.UUID | None:
    """The identity's owner_id (None ONLY for the none-mode implicit owner). Thin wrapper over
    owner_row_for so a caller that only needs the id keeps the same fail-closed contract."""
    row = owner_row_for(session, ident)
    return row.id if row is not None else None


def resolve_brain(session: Session, ident: Identity, brain_arg: str | None, request) -> Brain:
    """Resolve a `brain` argument (name OR id) to a single Brain in the caller's VISIBLE set (D5).

    - a valid uuid → that brain if visible, else not-found;
    - a name → the unique visible brain with that name; ambiguous → error listing candidates;
    - omitted → the sole visible brain; >1 → error asking the caller to specify.
    Resolves only within the visible set, so it never confirms a brain the caller can't see.

    Fourth surface: the visible set is ALSO confined to the presenting token's brain_scope
    via confine_to_token_scope, so a brain-scoped PAT sees only its ONE brain HERE — not just at the
    downstream authorize_brain re-gate. Without this, a scoped PAT that OMITTED `brain` while owning
    >1 brain hit the "Multiple brains available ({names})..." branch, which leaked the SIBLING BRAIN
    NAMES to a token scoped to a single brain (same metadata-leak family as the list-brains leak).
    After confinement such a caller resolves to its one scoped brain (no error), and the id/name
    not-found paths can never name a brain outside the token's scope. `request` (the HTTP Request /
    MCP request-shim) carries the bearer; None (a no-context call) is unconfined = fail-open to the
    identity's visible set, exactly as token_brain_scope_for_request reports for no bearer."""
    from stoa.auth.tokens import confine_to_token_scope
    from stoa.repository import list_brains
    from stoa.repository_auth import visible_brain_ids
    # C3: include group-shared brains (login-fresh groups + the caller's tenant filter). Empty groups
    # (none-mode / no group claim) → byte-identical. Resolve the caller row ONCE and derive both owner_id
    # and the tenant filter from it (no redundant second identity SELECT).
    row = owner_row_for(session, ident)
    visible = visible_brain_ids(session, (row.id if row is not None else None),
                                groups=ident.groups,
                                tenant_id=(row.tenant_id if row is not None else None))
    visible = confine_to_token_scope(visible, request, session)  # confine a brain-scoped PAT
    brains = list_brains(session, visible=visible)

    if brain_arg is None:
        if len(brains) == 1:
            return brains[0]
        if not brains:
            raise MCPToolError("No brains are available to you. Create one first.")
        names = ", ".join(b.name for b in brains)
        raise MCPToolError(f"Multiple brains available ({names}). Pass `brain` (a name or id).")

    # id path
    try:
        bid = uuid.UUID(brain_arg)
    except ValueError:
        bid = None
    if bid is not None:
        for b in brains:
            if b.id == bid:
                return b
        raise MCPToolError(f"Brain '{brain_arg}' not found. Call stoa_list_brains to see yours.")

    # name path
    matches = [b for b in brains if b.name == brain_arg]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise MCPToolError(f"Brain '{brain_arg}' not found. Call stoa_list_brains to see yours.")
    ids = ", ".join(str(b.id) for b in matches)
    raise MCPToolError(f"Multiple brains named '{brain_arg}'. Pass the id instead (one of: {ids}).")
