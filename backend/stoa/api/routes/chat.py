import json
import uuid
from collections.abc import Iterator

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session, sessionmaker

from stoa.api.deps import (
    get_llm_dep, get_session, get_session_factory_dep, get_settings_dep,
)
from stoa.api.schemas import (
    AnswerOut, AskRequest, CitationOut, RetrievalTraceOut, SourceOutProvenance,
    TraceChunkOut, TraceConceptOut, TraceStageOut,
)
from stoa.auth.deps import actor_identity_id, authorize_brain, current_identity
from stoa.auth.identity import Identity
from stoa.api.spend import SpendExceeded
from stoa.db import session_scope, tenant_scope
from stoa.providers.errors import ProviderError
from stoa.providers.llm import LLMProvider
from stoa.repository import get_brain
from stoa.repository_auth import get_identity_by_subject, visible_brain_ids
from stoa.retrieval.conversation import frame_question
from stoa.retrieval.pipeline import answer as run_answer
from stoa.retrieval.pipeline import (
    _synthesis_llm, _trace_view, build_partitions_for, record_answer, record_conversation_turn,
    resolve_write_embed_llm, resolve_write_tenant, retrieve, source_provenance_dicts,
    synthesize_stream,
)
from stoa.retrieval.schemas import ChatAnswer, Retrieval

router = APIRouter()


def _sources_out(chat: ChatAnswer) -> list[SourceOutProvenance]:
    """Map the pipeline's Source-keyed provenance → the REST shape. Free-text labels pass through
    (the REST surface is not the exfil-sensitive MCP surface; the frontend renders as text/links).
    stoa_url is the server-built, boundary-validated link — passed through byte-exact."""
    return [SourceOutProvenance(n=list(s.n), source_id=s.source_id, source_title=s.source_title,
                                brain_name=s.brain_name, brain_id=s.brain_id, stoa_url=s.stoa_url)
            for s in chat.sources]


def _trace_out(chat: ChatAnswer) -> RetrievalTraceOut | None:
    """Map the safe trace view → the REST shape (None passes through). Also maps the actual
    retrieved content (seed chunks + traversed concepts). Free-text (chunk text, concept/source
    names, brain names) is ingested content, passed through raw on the REST surface (the frontend
    renders it as text) — the exfil-sensitive MCP surface sanitizes it in tools._ask_trace instead."""
    t = chat.trace
    if t is None:
        return None
    return RetrievalTraceOut(
        stages=[TraceStageOut(name=st.name, ran=st.ran, detail=st.detail,
                              candidates=st.candidates, selected=st.selected) for st in t.stages],
        seed_source_ids=list(t.seed_source_ids), context_source_ids=list(t.context_source_ids),
        graph_depth=t.graph_depth,
        chunks=[TraceChunkOut(source_title=c.source_title, text=c.text,
                              brain_id=c.brain_id, brain_name=c.brain_name, score=c.score)
                for c in t.seed_chunks],
        concepts=[TraceConceptOut(name=c.name, type=c.type,
                                  brain_id=c.brain_id, brain_name=c.brain_name)
                  for c in t.concepts],
        models=(dict(t.models) if t.models else None))


def _answer_out(chat: ChatAnswer) -> AnswerOut:
    return AnswerOut(
        text=chat.text,
        citations=[CitationOut(n=c.n, source_title=c.source_title,
                               brain_name=c.brain_name, brain_id=c.brain_id, ref=c.ref)
                   for c in chat.citations],
        embedder_note=chat.embedder_note,
        retrieval_note=chat.retrieval_note,
        sources=_sources_out(chat),
        gap_note=chat.gap_note,
        trace=_trace_out(chat),
    )


def _brain_ids(session: Session, request: Request, ident: Identity,
               brain_id: str, also: list[str]) -> list[uuid.UUID]:
    """Parse ids (404 on malformed), require the primary brain to exist AND be in the caller's
    visible set, and DROP any `also` brains outside the visible set (never leak across a boundary)."""
    try:
        ids = [uuid.UUID(brain_id)] + [uuid.UUID(b) for b in also]
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
    if get_brain(session, ids[0]) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
    row = None if ident.source == "none" else get_identity_by_subject(session, ident.subject)
    owner_id = row.id if row is not None else None
    # Defense-in-depth: visible_brain_ids(None) is the NULL-owner set (none-mode's local brains).
    # A non-none caller now always resolves to a real owner_id (current_identity persists it); if it
    # somehow didn't, we must NOT hand them the NULL-owner set — treat as no-access (404), never
    # collapse into the implicit-owner scope (red-team CRITICAL).
    if ident.source != "none" and owner_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
    # C3: include group-shared brains (login-fresh groups + the caller's tenant filter). Empty groups
    # (none-mode / no group claim) → byte-identical. The primary/`also` visibility gate below is
    # unchanged — a group-shared brain simply becomes part of the visible set.
    visible = visible_brain_ids(session, owner_id, groups=ident.groups,
                                tenant_id=(row.tenant_id if row is not None else None))
    # Confine a brain-scoped PAT to its single brain on the READ path too. authorize_brain
    # enforces brain_scope on the WRITE path only (_authorize_file_back / require_brain), and /ask
    # reads without it — so intersect the visible set with the token's brain_scope here (None =
    # unconfined = all the identity's brains). Fail-closed: a scoped token asking about another owned
    # brain now 404s exactly like the write path, and an out-of-scope `also` brain is dropped.
    from stoa.auth.tokens import confine_to_token_scope
    visible = confine_to_token_scope(visible, request, session)  # confine a brain-scoped PAT
    if ids[0] not in visible:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
    return [ids[0]] + [b for b in ids[1:] if b in visible]  # primary + only-visible extras


def _conversation_for(session: Session, conversation_id: str | None, primary_brain_id: uuid.UUID,
                      ident: Identity):
    """Resolve + fail-closed-authorize the optional conversation. None → None (byte-identical
    single-turn path — no context load, no message writes). When set, the conversation must (all three,
    else 404 — mirroring _brain_ids' fail-closed posture, NEVER a 500):
      1. PARSE as a uuid (a malformed id is a clean 404, not a 500);
      2. EXIST and be PINNED to this brain (conv.brain_id == primary_brain_id) — a thread pinned to a
         different brain is not this brain's thread;
      3. be OWNED by the caller — resolved through the SAME owner/visibility path _brain_ids uses
         (get_identity_by_subject → the row id; None-owner = none-mode's implicit owner). A thread is
         PRIVATE to its owner: even a caller who can READ the (shared) brain cannot address another
         identity's conversation. In none-mode conv.owner_id is NULL and the caller's owner is None, so
         the local operator owns the local (NULL-owner) threads — byte-identical single-user.

    Returns the live Conversation ORM object (bound to the request session) so the caller can read its
    working_context; the id is re-resolved (session.get) inside the write step, so passing the object
    across to a detached session is never required."""
    if conversation_id is None:
        return None
    from stoa.models import Conversation
    try:
        cid = uuid.UUID(conversation_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="conversation not found")
    conv = session.get(Conversation, cid)
    if conv is None or conv.brain_id != primary_brain_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="conversation not found")
    # Resolve the caller's owner id the SAME way _brain_ids does (never a request field).
    owner_id = None if ident.source == "none" else (
        (r := get_identity_by_subject(session, ident.subject)) and r.id or None)
    # Defense-in-depth (mirrors _brain_ids): a non-none caller that somehow didn't resolve to a real
    # owner must NOT be handed the NULL-owner (implicit-operator) threads — treat as no-access (404).
    if ident.source != "none" and owner_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="conversation not found")
    if conv.owner_id != owner_id:  # thread privacy: a thread is addressable only by its owner
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="conversation not found")
    return conv


def _authorize_file_back(session: Session, request: Request, ident: Identity,
                         brain_ids: list[uuid.UUID], file_back: bool) -> None:
    """Gate file_back behind WRITE authz on the target brain (brain_ids[0], where record_answer
    files the answer Page + Event — keep this gate in sync with that write path). /ask itself
    authorizes only READ/visibility (_brain_ids), so without this a read-only grantee could WRITE
    an answer page into a brain they can't write to (security fix). Reuses the single
    authorize_brain chokepoint at min_role="write" — which also confines a read-scoped token even
    when its identity owns the brain — so it raises 403 when the caller lacks write (or 404 for a
    brain-scoped token pointed at another brain — fail-closed, never less restrictive than the read
    check). No-op when file_back is false (a plain read)."""
    if file_back:
        authorize_brain(session, request, ident, brain_ids[0], "write")


@router.post("/brains/{brain_id}/ask", response_model=AnswerOut)
def ask(brain_id: str, body: AskRequest, request: Request,
        session: Session = Depends(get_session),
        settings=Depends(get_settings_dep),
        llm=Depends(get_llm_dep),
        ident: Identity = Depends(current_identity)) -> AnswerOut:
    from stoa.mcp.deeplink import public_origin_for
    ids = _brain_ids(session, request, ident, brain_id, body.also_brain_ids)
    _authorize_file_back(session, request, ident, ids, body.file_back)
    # Resolve + fail-closed-authorize the optional conversation on the LIVE request session (an
    # invalid/foreign/malformed id is a clean 404 here, before any work). None = byte-identical path.
    conv = _conversation_for(session, body.conversation_id, ids[0], ident)
    # FIREWALL: the conversation's bounded working_context FRAMES the question (reference-resolution
    # only) — it is passed as the QUESTION, never merged into the citable context. Empty wc (or no
    # conversation) → frame_question returns the question UNCHANGED (byte-identical). Keep the RAW
    # question for persistence + the query Event.
    framed = frame_question(body.question, conv.working_context or "") if conv is not None \
        else body.question
    # Partition-builder seam: default None (no builder installed) keeps today's
    # inline single-session path (byte-identical). An optional deployment layer can install a builder
    # that decomposes the authorized brains into per-owner partitions.
    parts = build_partitions_for(session=session, ident=ident, brain_ids=ids)
    chat = run_answer(session=session, settings=settings, llm=llm, brain_ids=ids,
                      question=framed, raw_question=body.question, file_back=body.file_back,
                      file_back_title=body.title, chat_model=body.model,
                      public_origin=public_origin_for(settings, request),
                      include_trace=body.include_trace, partitions=parts,
                      actor_id=actor_identity_id(session, ident),  # attribute the query Event
                      conversation_id=(conv.id if conv is not None else None))
    return _answer_out(chat)


def _stream_done_payload(retrieval: Retrieval, *, gap_note: str, include_trace: bool) -> dict:
    """The `done` SSE payload: citations + provenance (sources, gap-note, trace).
    Built entirely from the in-memory retrieval + a precomputed gap_note, so it needs NO DB session
    at stream time (the request session is closed once the body streams). Mirrors AnswerOut so the
    frontend consumes the blocking + streaming shapes identically."""
    payload = {"citations": [{"n": c.n, "source_title": c.source_title,
                              "brain_name": c.brain_name, "brain_id": c.brain_id, "ref": c.ref}
                             for c in retrieval.citations],
               "embedder_note": retrieval.embedder_note,
               "retrieval_note": retrieval.retrieval_note,
               # SAME provenance shape persisted on the assistant Message (source_provenance_dicts) so
               # a reopened thread renders identically to this live `done` payload.
               "sources": source_provenance_dicts(retrieval.sources),
               "gap_note": gap_note}
    if include_trace:
        tv = _trace_view(retrieval)
        payload["trace"] = None if tv is None else {
            "stages": [{"name": st.name, "ran": st.ran, "detail": st.detail,
                        "candidates": st.candidates, "selected": st.selected} for st in tv.stages],
            "seed_source_ids": list(tv.seed_source_ids),
            "context_source_ids": list(tv.context_source_ids),
            "graph_depth": tv.graph_depth,
            # the ACTUAL retrieved content (visibility-scoped), mirroring RetrievalTraceOut.
            "chunks": [{"source_title": c.source_title, "text": c.text, "brain_id": c.brain_id,
                        "brain_name": c.brain_name, "score": c.score} for c in tv.seed_chunks],
            "concepts": [{"name": c.name, "type": c.type,
                          "brain_id": c.brain_id, "brain_name": c.brain_name} for c in tv.concepts],
            "models": (dict(tv.models) if tv.models else None)}
    return payload


def _ask_event_stream(*, llm: LLMProvider, brain_ids: list[uuid.UUID], question: str,
                      file_back: bool, file_back_title: str,
                      session_factory: sessionmaker[Session], retrieval: Retrieval,
                      done_payload: dict, actor_id: uuid.UUID | None = None,
                      raw_question: str | None = None,
                      conversation_id: uuid.UUID | None = None) -> Iterator[str]:
    """SSE generator: stream token events for the (already-retrieved) prompt, persist
    side-effects in a fresh session after generation (the request session is closed by the time
    the body streams), then emit a final `done` event with citations + provenance. On early close
    (client disconnect / Stop) the model loop is interrupted, so file-back is skipped — but the query
    is still logged. The done payload (citations/sources/gap_note/trace) is precomputed by the route
    from the retrieval, so no DB session is needed here; it's only sent if generation completed.

    `raw_question` (the UN-framed user question, None → `question`) is what the query Event logs
    AND what is persisted as the user Message — never the conversation-framing wrapper (FIREWALL). When
    `conversation_id` is set, this turn (user + assistant) is persisted + the working-context is
    regenerated in the SAME detached-session write step as record_answer (fail-open)."""
    completed = False
    parts: list[str] = []
    try:
        try:
            for delta in synthesize_stream(llm, retrieval):
                parts.append(delta)
                yield f"event: token\ndata: {json.dumps({'t': delta})}\n\n"
            completed = True
        except ProviderError as exc:
            # Headers are already sent, so we can't return an HTTP error — surface the typed,
            # actionable provider message inside the SSE stream instead of a generic string.
            yield f"event: error\ndata: {json.dumps({'message': str(exc)})}\n\n"
        except SpendExceeded as exc:
            # A spend cap hit mid-stream (the gate fires inside the provider's stream() after headers
            # are sent → can't be the clean 402 the non-streaming /ask returns). Surface the ACTIONABLE
            # cap message, NOT the generic "generation failed" (no-silent-failures: the user over their
            # cap must be told it's a spend limit, F3 red-team fix). SpendExceeded is not a ProviderError,
            # so this branch must precede the broad Exception handler or it'd be masked.
            yield f"event: error\ndata: {json.dumps({'message': str(exc)})}\n\n"
        except Exception:
            yield f"event: error\ndata: {json.dumps({'message': 'generation failed'})}\n\n"
    finally:
        # GeneratorExit (client disconnect / Stop) arrives at the `yield` in the loop above, not
        # here — so it can't interrupt this block. record_answer runs exactly once, on every path
        # (completed, mid-stream error, or early close), with file-back gated on `completed`.
        text = "".join(parts).strip()
        raw = raw_question if raw_question is not None else question
        with session_scope(session_factory) as s:
            # Write-tenant seam: this write lands on a fresh, DETACHED session
            # (the request session is closed by now), so the tenant must be armed EXPLICITLY here — a
            # request-scoped session-open hook can't reach it. An installed resolver picks the PRIMARY
            # brain's owner-tenant, which in the cross-brain/shared case differs from the requester's.
            # wt None (no resolver installed) => tenant_scope is a documented no-op (byte-identical).
            wt = resolve_write_tenant(session=s, brain_ids=brain_ids)
            with tenant_scope(s, wt):
                # Write-embed seam streaming parity: resolve WHOSE provider embeds the filed-back Page — the
                # PRIMARY brain's OWNER — INSIDE the armed write scope, exactly like the blocking path
                # (answer()). Default None resolver → the synthesis `llm` → byte-identical single-user.
                # Gated on the actual file-back condition (file_back AND completed — the same guard
                # record_answer uses) so a non-file-back / early-closed stream does NOT trigger a
                # needless owner-provider build; embed_llm=None then is byte-identical.
                embed_llm = resolve_write_embed_llm(s, brain_ids, llm) if (file_back and completed) else None
                # actor_id was resolved as a PLAIN UUID on the live request session before
                # this generator ran — the request session is closed here, so it can't be re-resolved.
                # The query Event logs the RAW question, never the conversation-framing wrapper.
                record_answer(session=s, brain_ids=brain_ids, question=raw, text=text,
                              file_back=(file_back and completed),
                              file_back_title=file_back_title, llm=llm, actor_id=actor_id,
                              embed_llm=embed_llm)
                # Persist this turn + regenerate the scratchpad in the SAME detached write step
                # (fail-open). conversation_id was validated on the LIVE request session pre-stream, so
                # it is trusted here; record_conversation_turn re-resolves the row on THIS session.
                if conversation_id is not None and brain_ids:
                    # Flush record_answer's OWN writes to the outer txn FIRST, so a record_answer write
                    # failure surfaces here (session_scope rolls back + re-raises) rather than being
                    # swallowed + mislabeled by record_conversation_turn's fail-open handler.
                    s.flush()
                    record_conversation_turn(session=s, conversation_id=conversation_id,
                                             brain_id=brain_ids[0], question=raw, answer_text=text,
                                             llm=llm, actor_id=actor_id,
                                             # reopened-provenance: persist the assistant turn's
                                             # sources — the SAME retrieval.sources the done payload
                                             # (built above) emits, mapped via the shared helper.
                                             sources=source_provenance_dicts(retrieval.sources))

    if completed:
        yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"


@router.post("/brains/{brain_id}/ask/stream")
def ask_stream(brain_id: str, body: AskRequest, request: Request,
               session: Session = Depends(get_session),
               settings=Depends(get_settings_dep),
               llm=Depends(get_llm_dep),
               session_factory=Depends(get_session_factory_dep),
               ident: Identity = Depends(current_identity)) -> StreamingResponse:
    from stoa.mcp.deeplink import public_origin_for
    from stoa.retrieval.provenance import gap_note_for
    ids = _brain_ids(session, request, ident, brain_id, body.also_brain_ids)
    # Gate file_back on the LIVE request session, BEFORE streaming starts, so a read-only grantee's
    # write attempt is a clean 403 HTTP error (not an SSE event) and never reaches record_answer's
    # file-back write in the generator's finally (security fix).
    _authorize_file_back(session, request, ident, ids, body.file_back)
    # Resolve + fail-closed-authorize the optional conversation on the LIVE request session,
    # BEFORE streaming starts, so an invalid/foreign/malformed id is a clean 404 (never an SSE event
    # after headers are sent). None = byte-identical path.
    conv = _conversation_for(session, body.conversation_id, ids[0], ident)
    # FIREWALL: frame the question with the conversation's bounded working_context (reference-resolution
    # only) — the FRAMED question drives retrieval + synthesis, never the citable context. Empty wc / no
    # conversation → unchanged question (byte-identical). Raw question is kept for persistence + the Event.
    framed = frame_question(body.question, conv.working_context or "") if conv is not None \
        else body.question
    # Partition-builder seam: SAME call as blocking /ask, so an installed
    # builder feeds per-owner partitions into BOTH endpoints. Default None = today's inline path.
    parts = build_partitions_for(session=session, ident=ident, brain_ids=ids)
    # Retrieve now, on the live request session (reads only), so retrieval errors surface as a
    # clean HTTP error before streaming starts. sources[] (with deep-links) are built here too.
    retrieval = retrieve(session=session, settings=settings, llm=llm,
                         brain_ids=ids, question=framed,
                         public_origin=public_origin_for(settings, request),
                         partitions=parts)
    # Compute the gap-note + freeze the done payload NOW, on the live session — the streaming body
    # runs after this session closes, so provenance must be resolved eagerly (fail-open: any error
    # in gap_note_for degrades to "").
    gap = gap_note_for(session, ids, retrieval.sources)
    done_payload = _stream_done_payload(retrieval, gap_note=gap, include_trace=body.include_trace)
    # Synthesis provider via the requester-synthesis seam (default = today's brain_ids[0] scoping,
    # byte-identical) — the SAME seam answer() uses, so an installed requester-synthesis resolver
    # (requester-pays / free-collaborator owner-pays) is honored on BOTH /ask endpoints. Was
    # `_chat_scoped_llm` here, which silently bypassed the seam on the streaming path (red-team fix).
    chat_llm = _synthesis_llm(session, llm, ids, body.model)
    # Resolve the acting identity as a PLAIN UUID NOW, on the LIVE request session — the generator's
    # record_answer runs in a fresh detached session after this one closes (an ORM object bound here
    # would be unusable there). Derived from current_identity, never a request field.
    actor_id = actor_identity_id(session, ident)
    gen = _ask_event_stream(
        llm=chat_llm, brain_ids=ids, question=body.question,
        file_back=body.file_back, file_back_title=body.title,
        session_factory=session_factory, retrieval=retrieval, done_payload=done_payload,
        actor_id=actor_id, raw_question=body.question,
        # Resolved + validated on the LIVE request session above → a PLAIN UUID that survives into
        # the generator's detached-session write (an ORM object bound here would be unusable there).
        conversation_id=(conv.id if conv is not None else None),
    )
    return StreamingResponse(gen, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
