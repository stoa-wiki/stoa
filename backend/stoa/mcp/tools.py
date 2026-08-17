from __future__ import annotations

import uuid

from pydantic import BaseModel
from sqlalchemy.orm import Session

from stoa.auth.identity import Identity
from stoa.mcp.sanitize import sanitize_text


class BrainSummary(BaseModel):
    id: str
    name: str
    auto_write: bool = False


class ListBrainsResult(BaseModel):
    brains: list[BrainSummary]


def list_brains_tool(*, session: Session, ident: Identity, request) -> ListBrainsResult:
    """Wraps list_brains + visible_brain_ids — the caller's visible set only.

    Third surface of the brain-listing leak: a brain-scoped PAT must be confined to its ONE
    brain on the LISTING too — the MCP twin of the fixed GET /brains leak. Without the confinement
    below, a token scoped to a single brain would enumerate ALL the owner's brain names+ids (the
    content tools ask/lookup already re-gate via authorize_brain, but this metadata-listing tool did
    not). `confine_to_token_scope` reads the presenting token's brain_scope off the MCP request-shim
    byte-identically to the HTTP path (mcp/auth.py); None = unconfined (all the identity's brains),
    else intersect the visible set down to the one scoped brain."""
    from stoa.auth.tokens import confine_to_token_scope
    from stoa.repository import list_brains
    from stoa.repository_auth import visible_brain_ids
    from stoa.mcp.brains import owner_row_for
    # C3: include group-shared brains (login-fresh groups + the caller's tenant filter). Empty groups
    # (none-mode / no group claim) → byte-identical. Resolve the caller row ONCE and derive both owner_id
    # and the tenant filter from it (no redundant second identity SELECT).
    row = owner_row_for(session, ident)
    visible = visible_brain_ids(session, (row.id if row is not None else None),
                                groups=ident.groups,
                                tenant_id=(row.tenant_id if row is not None else None))
    visible = confine_to_token_scope(visible, request, session)  # confine a brain-scoped PAT
    brains = list_brains(session, visible=visible)
    return ListBrainsResult(brains=[
        BrainSummary(id=str(b.id), name=b.name, auto_write=b.auto_write)
        for b in brains
    ])


from stoa.retrieval.pipeline import answer  # module-level so tests can monkeypatch tools.answer
from stoa.retrieval.pipeline import build_partitions_for  # partition-builder seam


class AskCitation(BaseModel):
    n: int
    source_title: str
    brain_name: str = ""
    brain_id: str = ""
    ref: str = ""


class AskSource(BaseModel):
    """A source backing the answer, with a resolvable deep-link an MCP client can render as a
    "view in stoa" link. `stoa_url` is SERVER-CONSTRUCTED from trusted internal ids only and
    validated at the assert_internal_https_url boundary — it is NEVER derived from document/LLM
    content and NEVER run through sanitize_text (that strips URLs). The free-text label fields
    (source_title/brain_name) ARE sanitized like citations. `stoa_url` is "" when a link couldn't be
    safely built (the source is still returned)."""
    n: list[int] = []                # citation number(s) this source backs (1-based)
    source_id: str = ""
    source_title: str = ""
    brain_name: str = ""
    brain_id: str = ""
    stoa_url: str = ""               # resolvable internal https deep-link; "" if unbuildable


class AskTraceStage(BaseModel):
    name: str
    ran: bool
    detail: str = ""
    # funnel counts (how many entered vs. survived this stage); None when not recorded. Trusted
    # server-computed integers — not ingested content, so they pass through untouched.
    candidates: int | None = None
    selected: int | None = None


class AskTraceChunk(BaseModel):
    """One retrieved seed chunk in the trace (round-4): the actual clean text stoa read + its
    source, brain-attributed. Free-text fields are sanitized at the return boundary (ingested
    content on the exfil-sensitive MCP surface)."""
    source_title: str = ""
    text: str = ""
    brain_id: str = ""
    brain_name: str = ""
    # the relevance score for this passage; a trusted server-computed float, passed through untouched.
    score: float | None = None


class AskTraceConcept(BaseModel):
    """One knowledge-graph concept the walk traversed, brain-attributed (round-4). Free-text is
    sanitized at the return boundary."""
    name: str = ""
    type: str = "entity"
    brain_id: str = ""
    brain_name: str = ""


class AskTrace(BaseModel):
    """The safe, caller-facing retrieval trace — ordered stages + the
    source ids the walk touched (visibility-scoped: they came from the caller's own authorized
    retrieval) + the ACTUAL retrieved content (the ranked seed `chunks` + traversed `concepts`,
    brain-attributed). Present only when the caller passed include_trace=True. Every free-text
    field is sanitized at the return boundary (chunk text / concept + source names are ingested
    content)."""
    stages: list[AskTraceStage] = []
    seed_source_ids: list[str] = []
    context_source_ids: list[str] = []
    graph_depth: int = 0
    chunks: list[AskTraceChunk] = []
    concepts: list[AskTraceConcept] = []
    # the models that derived the answer (embed | rerank | chat); None when not populated. These are
    # server-owned CONFIG strings (a model id), not ingested content, so they pass through untouched.
    models: dict[str, str] | None = None


class AskResult(BaseModel):
    answer: str
    citations: list[AskCitation]
    retrieval_note: str = ""
    # structured, deep-linkable provenance (a separate block, NOT links woven into `answer`).
    sources: list[AskSource] = []
    # a confident-only "stale/thin/conflicting" trust note; "" when nothing to flag.
    gap_note: str = ""
    # the retrieval trace — only when include_trace=True (keeps the hot path cheap).
    trace: AskTrace | None = None


def ask_tool(*, session, settings, llm, ident, question: str, brain, request,
             include_trace: bool = False) -> AskResult:
    """Resolve the brain (name/id), authorize read, call answer() → cited synthesis.

    Also returns a structured `sources[]` (each with a server-built `stoa_url`
    deep-link), an optional `trace` (when include_trace=True), and a confident-only `gap_note`.
    The deep-links are built from the caller's PUBLIC ORIGIN using TRUSTED internal ids only —
    never from ingested/LLM content — and each is validated at the assert_internal_https_url
    boundary (fail-open per source). authorize_brain already scoped retrieval to this one brain, so
    every source/trace id returned is one the caller is authorized to see (no cross-tenant leak)."""
    from fastapi import HTTPException
    from stoa.auth.deps import authorize_brain
    from stoa.mcp.brains import owner_id_for, resolve_brain
    from stoa.mcp.deeplink import public_origin_for
    from stoa.mcp.errors import MCPToolError
    b = resolve_brain(session, ident, brain, request)  # request → confine a brain-scoped PAT
    try:
        authorize_brain(session, request, ident, b.id, "read")
    except HTTPException as e:
        raise MCPToolError(f"Cannot access that brain ({e.detail}).")
    # Partition-builder seam: default None (no installed builder) → today's inline
    # single-session retrieval (byte-identical). An external layer can install a builder that decomposes
    # the authorized brains into per-owner partitions. The MCP surface resolves to exactly one authorized
    # brain (b.id), so brain_ids is [b.id]; `ident` is the MCP caller identity (its keys/tenant are
    # what an installed builder scopes on).
    parts = build_partitions_for(session=session, ident=ident, brain_ids=[b.id])
    # stamp the acting identity on the query log — attribution consistent with the REST /ask
    # path (the shared actor_identity_id helper). owner_id_for resolves ident.subject → the identity row id (already
    # the resolver used by resolve_brain above, so no new failure mode); None in none-mode (no real
    # actor). Without this, a query via the MCP surface (Claude.ai/ChatGPT) logged an UNATTRIBUTED
    # query Event, defeating the shared-brain audit trail.
    ans = answer(session=session, settings=settings, llm=llm,
                 brain_ids=[b.id], question=question,
                 public_origin=public_origin_for(settings, request),
                 include_trace=include_trace, partitions=parts,
                 actor_id=owner_id_for(session, ident))
    # embedder_note (mixed-embedder warning) intentionally omitted from the agent surface — it's
    # empty for the common uniform-embedder case; retrieval_note carries the fail-open transparency.
    #
    # Output sanitization (red-team F3): the answer text is LLM output and each
    # citation's source_title/brain_name is attacker-controllable ingested/brain-set content, so a
    # poisoned source could smuggle an auto-fetchable markdown/HTML image, an ANSI escape, or
    # invisible/tag-unicode characters out through the agent surface. Defense-in-depth (our
    # closed-world toolset is the primary mitigation) — sanitize every FREE-TEXT field here.
    # n / ref / brain_id are server-owned/trusted (a UUID, not ingested prose) and pass through
    # untouched. `stoa_url` is machine-built from those same trusted ids and already
    # validated at the assert_internal_https_url boundary, so it JOINS the trusted set — it must NOT
    # go through sanitize_text (which strips URLs and would mangle a real link). gap_note is
    # stoa-authored prose (not ingested content) but pass it through the chokepoint anyway for a
    # uniform "every returned free-text field is sanitized" invariant.
    return AskResult(
        answer=sanitize_text(ans.text),
        citations=[AskCitation(n=c.n, source_title=sanitize_text(c.source_title),
                               brain_name=sanitize_text(c.brain_name), brain_id=c.brain_id,
                               ref=c.ref)
                   for c in ans.citations],
        retrieval_note=ans.retrieval_note,
        sources=[AskSource(n=list(s.n), source_id=s.source_id,
                           source_title=sanitize_text(s.source_title),
                           brain_name=sanitize_text(s.brain_name), brain_id=s.brain_id,
                           stoa_url=s.stoa_url)  # trusted, validated URL — NOT sanitized
                 for s in ans.sources],
        gap_note=sanitize_text(ans.gap_note),
        trace=_ask_trace(ans.trace),
    )


def _ask_trace(view) -> "AskTrace | None":
    """Map the safe RetrievalTraceView → the MCP AskTrace shape (None passes through). Round-4 also
    maps the actual retrieved content. Chunk text, concept names, source titles, and brain names are
    ATTACKER-CONTROLLABLE ingested content, so every free-text field passes through sanitize_text at
    this boundary (same defense-in-depth as citations/sources — the exfil/spoof invariant). brain_id
    is a server-owned UUID and passes through untouched."""
    if view is None:
        return None
    return AskTrace(
        stages=[AskTraceStage(name=st.name, ran=st.ran, detail=sanitize_text(st.detail),
                              candidates=st.candidates, selected=st.selected)
                for st in view.stages],
        seed_source_ids=list(view.seed_source_ids),
        context_source_ids=list(view.context_source_ids),
        graph_depth=view.graph_depth,
        chunks=[AskTraceChunk(source_title=sanitize_text(c.source_title),
                              text=sanitize_text(c.text), brain_id=c.brain_id,
                              brain_name=sanitize_text(c.brain_name), score=c.score)
                for c in view.seed_chunks],
        concepts=[AskTraceConcept(name=sanitize_text(c.name), type=c.type, brain_id=c.brain_id,
                                  brain_name=sanitize_text(c.brain_name))
                  for c in view.concepts],
        # models are server-owned config ids (embed/rerank/chat), NOT ingested content — pass through
        # untouched (same trusted-set rationale as brain_id/stoa_url).
        models=(dict(view.models) if view.models else None),
    )


class EntityClaim(BaseModel):
    text: str
    status: str = "active"


class EntityRel(BaseModel):
    relation: str
    other_entity: str
    direction: str


class EntityInfo(BaseModel):
    name: str
    type: str = "entity"
    aliases: list[str] = []
    summary: str = ""


class LookupEntityResult(BaseModel):
    entity: EntityInfo
    claims: list[EntityClaim]
    relationships: list[EntityRel]
    truncated: bool = False  # some claims/relationships were capped — the view is partial


def lookup_entity_tool(*, session, ident, name: str, brain, request,
                       detail: str = "concise") -> LookupEntityResult:
    """Resolve brain → authorize read → lookup_entity → structured graph facts.
    detail='full' includes superseded claims (the 'maintained over time' view)."""
    from fastapi import HTTPException
    from stoa.auth.deps import authorize_brain
    from stoa.repository import lookup_entity
    from stoa.mcp.brains import resolve_brain
    from stoa.mcp.errors import MCPToolError
    b = resolve_brain(session, ident, brain, request)  # request → confine a brain-scoped PAT
    try:
        authorize_brain(session, request, ident, b.id, "read")
    except HTTPException as e:
        raise MCPToolError(f"Cannot access that brain ({e.detail}).")
    res = lookup_entity(session, b.id, name, include_superseded=(detail == "full"))
    if res is None:
        raise MCPToolError(f"No entity named '{name}' in this brain. "
                           f"Try stoa_ask, or check the exact name.")
    # Output sanitization (red-team F3): entity name/summary/aliases, claim text, and
    # relationship neighbour-names are all raw ingested content — an attacker's poisoned source could
    # plant an auto-fetchable markdown/HTML image, ANSI escapes, or invisible/tag-unicode smuggling
    # here. Sanitize every free-text field at this return boundary (defense-in-depth). `type`,
    # `status`, and `direction` are our own constrained enums, not ingested prose, so they pass as-is.
    return LookupEntityResult(
        entity=EntityInfo(name=sanitize_text(res.node.name), type=res.node.type,
                          aliases=[sanitize_text(a) for a in (res.node.aliases or [])],
                          summary=sanitize_text(res.node.summary)),
        claims=[EntityClaim(text=sanitize_text(c.text), status=c.status) for c in res.claims],
        relationships=[EntityRel(relation=sanitize_text(r.relation),
                                 other_entity=sanitize_text(r.other_name),
                                 direction=r.direction) for r in res.relationships],
        truncated=res.truncated,
    )


class IngestAccepted(BaseModel):
    job_id: str
    status: str = "queued"
    brain: str
    review_required: bool


class IngestUploadInstruction(BaseModel):
    """Returned by stoa_ingest_document(path=...) on the REMOTE (HTTP) transport, where the server
    cannot reach the caller's disk. Distinct from IngestAccepted (NO job_id) so it can never be
    mistaken for 'ingested'. Carries every way to finish; each client acts on the one it supports."""
    status: str = "upload_required"
    brain: str
    message: str          # human+agent text (sanitized): upload command, magic link, attach-to-chat
    upload_url: str       # the existing authenticated POST route a code-capable agent can call
    magic_link: str       # one-click deep-link to the pre-targeted web upload (NOT a credential)


class IngestStatus(BaseModel):
    status: str
    stage: str = ""
    awaiting_review: bool = False
    error: str = ""


def _dispatch_ingest(*, session_factory, settings, providers, brain_id, content, file_uri,
                     title, source_note, mode, raw_bytes: bytes | None = None,
                     filename: str | None = None) -> "uuid.UUID":
    """Create the analyze job + dispatch run_analyze_job (SAME path as the UI: retry + progress panel).

    Byte source, in priority: pre-resolved `raw_bytes`+`filename` (the path branch — a real file, its
    true extension preserved so MarkItDown parses it), else `content` (text), else `file_uri` (storage
    key). Tests monkeypatch this so they don't need providers/storage."""
    from stoa.api.routes.ingest import _create_job
    from stoa.ingest.pipeline import _raw_key
    from stoa.ingest.runner import run_analyze_job
    storage = providers["storage"]; llm = providers["llm"]; converter = providers["converter"]
    source_id = uuid.uuid4()
    if raw_bytes is not None:
        raw = raw_bytes
        fname = filename or ((title or "mcp-document") + ".bin")
    elif content is not None:
        raw = content.encode()
        fname = (title or "mcp-document") + ".md"
    else:
        fname = (title or "mcp-document") + ".md"
        try:
            raw = storage.get(file_uri)
        except Exception:
            from stoa.mcp.errors import MCPToolError
            raise MCPToolError(f"Could not read file_uri '{file_uri}' — check the path/permissions.")
    # Pre-ingest storage gate: refuse NEW ingest at a configured cap BEFORE writing any bytes. The
    # MCP ingest tool bypasses the HTTP upload guard, so this seam is the ONLY guard on the
    # content=/file_uri= MCP ingest path. Default (no installed gate) is a no-op (self-host byte-identical).
    from stoa.api.ingest_gate import IngestGateContext, check_ingest
    check_ingest(IngestGateContext(brain_id=brain_id, incoming_bytes=len(raw)))
    # Pre-ingest BYO-key gate (SYNCHRONOUS): resolve the write-job provider for this brain's tenant
    # BEFORE writing any bytes / queuing a job. A KEYLESS tenant (no key for its selected provider) raises a
    # ProviderError here — surfaced as a clean MCPToolError by ingest_document_tool (the analyze runs async on
    # a raw thread, so a keyless raise there would be invisible to the client). NOTE (F1): this catches the
    # keyless-workspace case only; a KEYED tenant whose brain routes a stage to an UNKEYED provider is caught
    # at DISPATCH by _assert_key_present → a clean job error (build-to-validate cannot see a per-stage
    # override). Build-to-validate then discard: the durable worker rebuilds from brain_id (RT-6), and no
    # spend/egress/key guard fires at construction. Default (no resolver) returns `llm` without a session →
    # byte-identical.
    from stoa.ingest.runner import _resolve_write_job_llm
    _resolve_write_job_llm(session_factory=session_factory, brain_id=brain_id, default_llm=llm)
    raw_key = _raw_key(brain_id, source_id, fname)
    storage.put(raw_key, raw)
    job_input = {"raw_key": raw_key, "source_id": str(source_id), "brain_id": str(brain_id),
                 "filename": fname, "context_note": source_note or "", "description": source_note or "",
                 "denoise": True, "mode": mode}
    job_id = _create_job(session_factory, brain_id=brain_id, kind="analyze",
                         job_input=job_input, max_attempts=settings.ingest_max_attempts)
    # dispatch off-thread exactly like the route (BackgroundTasks in the route; here a thread since
    # MCP tools are sync). A thread keeps the minutes-long pipeline off the response. Like the UI
    # route's BackgroundTasks, this is in-process: a process death before the worker claims the job
    # leaves it `pending` (not reclaimed by the recovery sweep, which only reclaims stale
    # `running`/due `retrying`) — a true durable queue is a documented follow-up.
    import threading
    from stoa.ingest.dispatch import dispatch
    # Tenant + write-job-provider resolution NOTE (public-clean; resolved WORKER-SIDE from brain_id, never
    # threaded across this hop as a live value). This is a RAW thread, so contextvars are thread-local and
    # RESET here — an ambient request-scoped tenant would NOT survive it. So neither the DB-write tenant NOR
    # the write-job LLM provider is passed over as a live object; both are RECONSTRUCTED worker-side from
    # `brain_id`: the work session is armed to the job's tenant inside run_with_retry (via the inert
    # `_job_tenant_resolver` seam), and the provider that EXTRACT/RECONCILE/embed run on is resolved in
    # run_analyze_job via the inert `_write_job_llm_resolver` seam. Both default to no-op → the
    # single-user engine is byte-identical (`llm` unchanged, no arming). Resolving from brain_id (not a
    # threaded live value) is exactly what lets a future durable-queue worker rebuild the job from the
    # persisted IngestJob.job_input identically.
    #
    # The enqueue seam wraps ONLY the run-later primitive (the thread spawn). The synchronous pre-flight
    # above (storage.put + byte resolution) stays BEFORE dispatch (RT-10). The DEFAULT spawns the thread
    # inline exactly as before (byte-identical); an installed dispatcher ignores `run` and enqueues by
    # identity (job_id/kind), rebuilding worker-side from the persisted IngestJob.job_input (RT-6).
    dispatch(lambda: threading.Thread(target=run_analyze_job, kwargs=dict(
        session_factory=session_factory, settings=settings, storage=storage, converter=converter,
        llm=llm, job_id=job_id, brain_id=brain_id, filename=fname, raw_bytes=raw,
        context_note=source_note or "", description=source_note or "", denoise=True, mode=mode,
        source_id=source_id), daemon=True).start(), job_id=job_id, kind="analyze")
    return job_id


def ingest_document_tool(*, session, settings, providers, session_factory, ident,
                         content, file_uri, path=None, title, brain, source_note, request):
    """Authorize write → read the brain's auto_write → ingest, topology-adaptively.

    - `path` on LOCAL (stdio): read the file off disk (OS-fenced) → same pipeline as text/upload.
    - `path` on REMOTE (HTTP): the server can't reach the caller's disk (and must never read its own),
      so return an IngestUploadInstruction (upload command + magic link + attach-to-chat), no job.
    - `content`/`file_uri`: unchanged.
    Returns IngestAccepted (dispatched) or IngestUploadInstruction (remote path). The write posture is
    read SERVER-SIDE from the brain; there is no tool parameter for it."""
    from fastapi import HTTPException
    from stoa.auth.deps import authorize_brain
    from stoa.mcp.brains import resolve_brain
    from stoa.mcp.errors import MCPToolError
    from stoa.mcp import ingest_io

    if not content and not file_uri and not path:
        raise MCPToolError("Provide a file `path`, `content` (text), or `file_uri`.")
    b = resolve_brain(session, ident, brain, request)  # request → confine a brain-scoped PAT
    try:
        authorize_brain(session, request, ident, b.id, "write")
    except HTTPException as e:
        raise MCPToolError(f"Cannot write to that brain ({e.detail}).")

    raw_bytes = filename = None
    if path:
        if ingest_io.current_topology() == "remote":
            # SECURITY GATE: never read the server's own disk for a network caller. Hand back the
            # out-of-band upload instruction instead. (Sanitized by the wrapper in server.py.)
            return ingest_io.build_upload_instruction(
                public_origin=getattr(settings, "auth_public_origin", "") or "",
                brain_id=str(b.id), brain_name=b.name, path=path)
        raw_bytes, filename = ingest_io.resolve_local_file(path, max_mb=settings.mcp_max_file_mb)

    mode = "auto" if bool(b.auto_write) else "review"
    # An installed pre-ingest gate (e.g. a storage cap) may refuse this NEW ingest — surface it as a
    # clean tool error, never a raw 500. Default (no gate) never raises, so this is byte-identical self-host.
    # A keyless tenant's BYO-key pre-flight raises a ProviderError — surface the friendly nudge too.
    from stoa.api.ingest_gate import IngestBlocked
    from stoa.providers.errors import ProviderError
    try:
        job_id = _dispatch_ingest(session_factory=session_factory, settings=settings, providers=providers,
                                  brain_id=b.id, content=content, file_uri=file_uri, title=title,
                                  source_note=source_note, mode=mode,
                                  raw_bytes=raw_bytes, filename=filename)
    except IngestBlocked as e:
        raise MCPToolError(str(e))
    except ProviderError as e:
        raise MCPToolError(str(e))
    return IngestAccepted(job_id=str(job_id), brain=b.name, review_required=(mode == "review"))


def ingest_status_tool(*, session, ident, job_id: str, brain, request) -> IngestStatus:
    """Poll an ingest job, authorized via the job's brain.
    `brain` is accepted for a uniform tool contract; authorization is via the job's own brain_id,
    so it's advisory today (a brain mismatch is not rejected)."""
    from fastapi import HTTPException
    from stoa.auth.deps import authorize_brain
    from stoa.mcp.errors import MCPToolError
    from stoa.models import IngestJob, Source
    # Security: BOTH not-found cases below must be INDISTINGUISHABLE — a distinct message for the
    # "real job in a brain you can't see" case is a cross-tenant existence oracle (red-team F4): a
    # caller could confirm a job UUID maps to a real job in another tenant. So we raise the IDENTICAL
    # error for (a) the id belongs to no job and (b) the id is a real job whose brain the caller can't
    # read — mirroring the HTTP twin (deps.require_job), which returns a uniform "job not found" for
    # both. The bad-uuid case stays distinct: a malformed uuid literally can't be a real job id, so
    # it's a client formatting error, not an existence signal.
    _NOT_FOUND = "Job not found."
    try:
        jid = uuid.UUID(job_id)
    except ValueError:
        raise MCPToolError("Invalid job_id.")
    job = session.get(IngestJob, jid)
    if job is None:
        raise MCPToolError(_NOT_FOUND)
    try:
        authorize_brain(session, request, ident, job.brain_id, "read", not_found_detail="job not found")
    except HTTPException:
        # authorize_brain raises 404 (no access / not found — indistinguishable) with the uniform
        # "job not found" detail; a read-scoped/brain-scoped token could raise 403. Collapse ALL of
        # these to the SAME _NOT_FOUND as the "job is None" branch so no observable difference leaks
        # whether the job is real-but-unseen vs. nonexistent. (Do NOT interpolate e.detail here — that
        # is exactly how the two messages drifted apart and re-opened the oracle.)
        raise MCPToolError(_NOT_FOUND)
    awaiting = False
    if job.source_id is not None:
        src = session.get(Source, job.source_id)
        awaiting = bool(src and src.status == "review" and src.staged_plan is not None)
    # Output sanitization (red-team F3): `error` is the last returned free-text field
    # and must go through the chokepoint like every other. Today `error_detail` is provider/model
    # text (no demonstrated poisoned-document path), so this is defense-in-depth consistency — but
    # the invariant "every returned free-text field is sanitized" holds uniformly. status/stage are
    # our own constrained enums; awaiting_review is a bool.
    return IngestStatus(status=job.status, stage=job.stage or "",
                        awaiting_review=awaiting, error=sanitize_text(job.error_detail or ""))
