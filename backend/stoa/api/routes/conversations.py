"""Conversation CRUD REST endpoints for the threads-history sidebar.

The chat engine (`/ask`) already persists turns into a Conversation when handed a `conversation_id`,
but there was NO way to create/list/read/delete threads from the app. These four additive endpoints
close that gap:

  * GET    /brains/{brain_id}/conversations          — the CALLER's threads for a brain, newest-first
  * POST   /brains/{brain_id}/conversations          — create an empty thread owned by the caller
  * GET    /conversations/{conversation_id}/messages — the transcript, oldest-first
  * DELETE /conversations/{conversation_id}          — delete the caller's thread (messages cascade)

FAIL-CLOSED + THREAD-PRIVATE everywhere. A thread is PRIVATE to its owner: even a caller who can READ
a (shared) brain cannot see, read, or delete another identity's conversation. Cross-owner / cross-brain
/ malformed / non-existent all resolve to 404 (never leak existence, never 500). This mirrors the
fail-closed conversation-ownership rule already enforced by chat.py::_conversation_for.

none-mode: the caller's owner_id is None → the NULL-owner threads (the local operator's), so the
single-user path is byte-identical."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.api.deps import get_session
from stoa.api.schemas import (
    ConversationCreate, ConversationMessagesOut, ConversationOut, MessageOut,
)
from stoa.auth.deps import authorize_brain, current_identity, require_brain
from stoa.auth.identity import Identity
from stoa.models import Conversation, Message
from stoa.repository_auth import get_identity_by_subject

router = APIRouter()


def _to_out(conv: Conversation) -> ConversationOut:
    return ConversationOut(id=str(conv.id), title=conv.title or "", updated_at=conv.updated_at)


def _caller_owner_id(session: Session, ident: Identity):
    """Resolve the caller's persisted identity-row id (None in none-mode / implicit owner). Mirrors
    brains._owner_id_for's fail-closed convention: a non-none caller is always persisted by
    current_identity, so a row exists — if it somehow doesn't, returning None would hand the caller the
    NULL-owner scope (the red-team collapse), so fail-closed 401 instead. None is reserved strictly for
    the none-mode implicit owner."""
    if ident.source == "none":
        return None
    row = get_identity_by_subject(session, ident.subject)
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Identity could not be resolved.",
                            headers={"WWW-Authenticate": "Bearer"})
    return row.id


def _owned_conversation(session: Session, request: Request, ident: Identity,
                        conversation_id: str) -> Conversation:
    """Resolve + fail-closed-authorize a conversation the caller may act on, else 404 (never a 500,
    never a leak). All of (mirroring chat.py::_conversation_for):
      1. PARSE as a uuid (a malformed id is a clean 404);
      2. EXIST (session.get → 404 if None);
      3. its BRAIN is readable by the caller — authorize_brain(..., "read") confines the token's
         brain-scope AND checks the caller can reach the brain (404 no-access / out-of-scope token /
         cross-owner brain; fail-closed 401 on an unresolvable non-none identity). This is why even the
         caller's OWN thread on a brain their PRESENTING token isn't scoped to is 404;
      4. be OWNED by the caller — thread privacy: a co-grantee who can read the shared brain still
         cannot address another identity's thread. In none-mode conv.owner_id is NULL and the caller's
         owner is None, so the local operator owns the local threads — byte-identical single-user.
    """
    try:
        cid = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="conversation not found")
    conv = session.get(Conversation, cid)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="conversation not found")
    # Brain-read authz + token brain-scope confinement + fail-closed owner resolution (401 on an
    # unresolvable non-none identity). Uses the single authorize_brain chokepoint; "conversation not
    # found" so a no-access/out-of-scope caller can't tell the id maps to a real conversation.
    authorize_brain(session, request, ident, conv.brain_id, "read",
                    not_found_detail="conversation not found")
    # Thread privacy: only the owner may address the thread (resolve the same fail-closed way).
    owner_id = _caller_owner_id(session, ident)
    if conv.owner_id != owner_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="conversation not found")
    return conv


@router.get("/brains/{brain_id}/conversations", response_model=list[ConversationOut])
def list_conversations(bid: uuid.UUID = Depends(require_brain("read")),
                       session: Session = Depends(get_session),
                       ident: Identity = Depends(current_identity)) -> list[ConversationOut]:
    """The CALLER's threads for this brain, newest-first (updated_at desc). require_brain('read')
    confines the brain (404 for a no-access / out-of-scope caller); the owner_id filter then keeps a
    co-grantee from seeing the owner's private threads (thread privacy). none-mode → the NULL-owner
    threads (single-user byte-identical)."""
    owner_id = _caller_owner_id(session, ident)
    q = select(Conversation).where(Conversation.brain_id == bid)
    q = q.where(Conversation.owner_id.is_(None) if owner_id is None
                else Conversation.owner_id == owner_id)
    q = q.order_by(Conversation.updated_at.desc())
    return [_to_out(c) for c in session.execute(q).scalars()]


@router.post("/brains/{brain_id}/conversations", response_model=ConversationOut,
             status_code=status.HTTP_201_CREATED)
def create_conversation(body: ConversationCreate | None = None,
                        bid: uuid.UUID = Depends(require_brain("read")),
                        session: Session = Depends(get_session),
                        ident: Identity = Depends(current_identity)) -> ConversationOut:
    """Create an empty thread owned by the caller. require_brain('read') gates + confines the brain;
    owner_id is stamped from the caller (like brains.create) so the thread is private from birth.
    tenant_id is left to the inert row-scope seam (NULL in OSS/none-mode → byte-identical). NOTE: the
    conversations/messages tables are NOT yet in managed's Tier-3 set, so the managed before_flush
    stamper does not arm their tenant_id today — a managed-edition follow-up (the
    cross-tenant Tier-3 drift test will fire loudly when these live tables go in, forcing that
    reconciliation). Body is optional — a bare POST creates an empty-title thread."""
    title = (body.title if body is not None else "") or ""
    conv = Conversation(brain_id=bid, title=title, owner_id=_caller_owner_id(session, ident))
    session.add(conv)
    session.flush()
    return _to_out(conv)


@router.get("/conversations/{conversation_id}/messages", response_model=ConversationMessagesOut)
def get_conversation_messages(conversation_id: str, request: Request,
                              session: Session = Depends(get_session),
                              ident: Identity = Depends(current_identity)) -> ConversationMessagesOut:
    """The thread's transcript, OLDEST-first (created_at asc). Scope + owner guarded via
    _owned_conversation → 404 for another owner's / out-of-scope / malformed / non-existent thread."""
    conv = _owned_conversation(session, request, ident, conversation_id)
    rows = session.execute(
        select(Message).where(Message.conversation_id == conv.id)
        .order_by(Message.created_at.asc())).scalars()
    # reopened-provenance: return the assistant turn's stored sources (JSONB list of dicts) so a
    # reopened thread renders clickable [n] + a Sources block. Pydantic coerces each dict into
    # SourceOutProvenance (shared field names); a user turn / legacy null → None (renders as prose).
    messages = [MessageOut(role=m.role, text=m.text, created_at=m.created_at, sources=m.sources)
                for m in rows]
    return ConversationMessagesOut(conversation=_to_out(conv), messages=messages)


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(conversation_id: str, request: Request,
                        session: Session = Depends(get_session),
                        ident: Identity = Depends(current_identity)) -> Response:
    """Delete the caller's thread; its messages cascade at the DB level (messages.conversation_id is an
    ON DELETE CASCADE FK). Scope + owner guarded via _owned_conversation → 404 for another owner's /
    out-of-scope / malformed / non-existent thread (never a leak, never a 500)."""
    conv = _owned_conversation(session, request, ident, conversation_id)
    session.delete(conv)
    session.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
