import logging
import re
import uuid

from fastapi import (
    APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.api.deps import (
    get_llm_dep, get_session, get_session_factory_dep, get_settings_dep, get_storage_dep,
)
from stoa.api.routes.ingest import _create_job
from stoa.api.schemas import (
    AutoWriteOut, AutoWriteUpdate, BrainCreate, BrainModelsUpdate, BrainOut, CurationSharedOut,
    CurationSharedUpdate, ExportOut, ImportOut, ModelsSharedOut, ModelsSharedUpdate, ReembedRequest,
    SharedByOut,
)
from stoa.auth.deps import (
    authorize_brain, authorize_brain_owner, current_identity, is_brain_owner, require_brain,
    require_brain_erase, require_brain_owner, require_owner,
)
from stoa.auth.identity import Identity
from stoa.bundle.export import export_full, export_zip_bytes
from stoa.bundle.importer import import_brain
from stoa.bundle.layout import brain_prefix, uri_to_key
from stoa.bundle.rdf import graph_to_jsonld
from stoa.ingest.dispatch import dispatch
from stoa.ingest.runner import run_reembed_job
from stoa.models import Brain
from stoa.models import Identity as IdentityRow
from stoa.providers.egress_lock import EgressLockError, allowed_prefixes, assert_allowed
from stoa.providers.models import Task, provider_of, resolve_model_config
from stoa.repository import create_brain, get_brain, list_brains
from stoa.repository_auth import get_identity_by_subject, visible_brain_ids
from stoa.repository_copy import copy_brain
from stoa.settings_store import effective_settings

router = APIRouter()
log = logging.getLogger(__name__)


def _to_out(b, shared: bool = False, shared_by: SharedByOut | None = None) -> BrainOut:
    # `shared`/`shared_by` are the additive owned-vs-shared signal. They default off, so every
    # existing caller (create, get_one, copy) stays semantically inert — the two new keys serialize
    # as {"shared": false, "shared_by": null} (additive + back-compat), only list_all populates them.
    return BrainOut(id=str(b.id), name=b.name, description=b.description or "",
                    embed_model_id=b.embed_model_id or "", embed_dim=b.embed_dim,
                    auto_write=b.auto_write, curation_shared=b.curation_shared,
                    models_shared=b.models_shared,
                    shared=shared, shared_by=shared_by)


def _resolve_shared_by(session, owner_id) -> SharedByOut:
    """Human label for a brain's owner (display_name → email → short-uuid), for the shared_by field."""
    o = session.get(IdentityRow, owner_id)
    if o is None:
        return SharedByOut(id=str(owner_id), name=str(owner_id)[:8])
    return SharedByOut(id=str(o.id), name=(o.display_name or o.email or str(o.id)[:8]))


def _shared_fields(session, brain, caller_owner_id) -> tuple[bool, SharedByOut | None]:
    """The owned-vs-shared signal for ONE brain: shared = the caller is a REAL identity and the brain
    is owned by someone else (reached via a grant). In none-mode (caller_owner_id None) nothing is ever
    shared — single-user UX byte-identical. Used by BOTH list_all and get_one so a single-brain fetch is
    consistent with the list (the dashboard reads the list; other consumers may read get_one)."""
    is_shared = (caller_owner_id is not None and brain.owner_id is not None
                 and brain.owner_id != caller_owner_id)
    return is_shared, (_resolve_shared_by(session, brain.owner_id) if is_shared else None)


def _owner_id_for(session, ident: Identity):
    """Resolve the persisted identity row id for the caller (None in none-mode / implicit owner).

    Defense-in-depth: a non-none caller is always persisted by current_identity, so a row exists. If
    it somehow doesn't, returning None here would (in create) make a NULL-owner brain and (in the
    visible list) hand the caller the NULL-owner scope — the red-team CRITICAL collapse. Fail-closed
    401 instead; None is reserved strictly for the none-mode implicit owner."""
    if ident.source == "none":
        return None
    row = get_identity_by_subject(session, ident.subject)
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Identity could not be resolved.",
                            headers={"WWW-Authenticate": "Bearer"})
    return row.id


@router.post("/brains", response_model=BrainOut, status_code=status.HTTP_201_CREATED)
def create(body: BrainCreate, session: Session = Depends(get_session),
           settings=Depends(get_settings_dep),
           ident: Identity = Depends(current_identity)) -> BrainOut:
    from stoa.providers.models import default_embedder
    eff = effective_settings(settings, session)
    model, dim = default_embedder(eff)
    snapshot: dict[str, str] = {}
    calibrated: dict | None = None
    if eff.llm_provider != "fake":
        # Gate: a brain needs a usable embedder AND inference model from a configured provider —
        # surface that now (friendly 422) instead of failing at first ingest.
        cfg = resolve_model_config(eff)
        if not model or not cfg.model_for(Task.CHAT):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=("No usable provider is configured. Open Settings → Models & providers and "
                        "configure a provider with both an embedding model and an inference model "
                        "(e.g. Bedrock, OpenAI, or local Ollama) before creating a brain."))
        # Snapshot the instance's current per-stage suggestions into the brain so it owns concrete
        # models from creation. A later instance-default change does NOT retroactively move it; the
        # user edits these per-stage. (The embedder is snapshotted separately, above.)
        snapshot = {t.value: cfg.model_for(t)
                    for t in (Task.DESCRIBE, Task.EXTRACT, Task.RECONCILE, Task.CHAT)}
        # Per-embedder auto-calibration (zero-thought): derive this brain's semantic-cosine knobs for
        # its PINNED embedder — table-first (a known embedder like Titan/bge-small needs NO call), else
        # a runtime probe. Best-effort: any failure leaves calibrated_thresholds NULL → global Settings
        # fallback (byte-identical), never blocks creation. The `fake` provider skips this (stays NULL).
        from stoa.calibration import calibration_for_new_brain
        from stoa.providers.llm import get_llm
        calibrated = calibration_for_new_brain(
            eff, model, get_llm(eff).for_embedder(model or None).embed)
    reranker_default = (eff.model_reranker or "") if eff.llm_provider != "fake" else ""
    brain = create_brain(session, name=body.name, description=body.description,
                         embed_model_id=model, embed_dim=dim, task_model_overrides=snapshot,
                         reranker_model_id=reranker_default,
                         owner_id=_owner_id_for(session, ident),
                         calibrated_thresholds=calibrated)
    session.flush()
    # Seed the domain-agnostic self-building vocabulary. Silent + invisible —
    # types ride ingest→review invisibly. Two deliberate choices here:
    #   * resolve the embedder in the BODY (after the friendly no-provider gate above), NOT as a route
    #     dependency — an eager get_llm_dep would 502 on an unconfigured provider before the 422 gate;
    #   * embed via the RAW provider (bound to the brain's pinned model), NOT BrainEmbedder, so seeding
    #     never stamps brain.embed_dim (it stays the lazy sentinel until the first real ingest).
    # Best-effort: seed_entity_types nulls an embedding on failure (e.g. a local embedder whose extra
    # isn't installed) so brain creation never breaks; missing seed embeddings backfill on re-embed.
    from stoa.providers.llm import get_llm
    from stoa.vocab import seed_entity_types
    seed_embedder = get_llm(eff).for_embedder(brain.embed_model_id or None)
    seed_entity_types(session, brain, embed_fn=seed_embedder.embed)
    session.flush()
    return _to_out(brain)


@router.get("/brains", response_model=list[BrainOut])
def list_all(request: Request, session: Session = Depends(get_session),
             ident: Identity = Depends(current_identity)) -> list[BrainOut]:
    # Confine a brain-scoped PAT to its single brain on the list too (sibling of the /ask
    # read-leak): without this a token scoped to one brain would enumerate ALL the owner's brains.
    # None = unconfined (all the identity's brains); else intersect down to the one scoped brain.
    from stoa.auth.tokens import confine_to_token_scope
    # Resolve the caller row ONCE and derive BOTH owner_id and the tenant filter from it (no redundant
    # second identity SELECT). Fail-closed 401 on an unresolvable non-none identity — mirrors
    # _owner_id_for, so a non-none caller is never handed the NULL-owner (implicit-operator) scope.
    row = None if ident.source == "none" else get_identity_by_subject(session, ident.subject)
    if ident.source != "none" and row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Identity could not be resolved.",
                            headers={"WWW-Authenticate": "Bearer"})
    caller_owner_id = row.id if row is not None else None
    # C3: include group-shared brains (ident.groups is login-fresh + freshness-filtered; the tenant
    # filter confines group matching to the caller's own tenant). Empty groups → byte-identical.
    visible = visible_brain_ids(session, caller_owner_id, groups=ident.groups,
                                tenant_id=(row.tenant_id if row is not None else None))
    visible = confine_to_token_scope(visible, request, session)  # confine a brain-scoped PAT
    brains = list_brains(session, visible=visible)
    # Owned-vs-shared: a brain is "shared with me" when the caller is a REAL identity and the brain
    # is owned by someone else (reached via a grant). In none-mode (caller_owner_id is None) nothing
    # is ever shared — single-user UX stays byte-identical. Batch-load the other-owners' identity rows
    # (one query) to label shared_by without an N+1.
    shared_owner_ids = {
        b.owner_id for b in brains
        if caller_owner_id is not None and b.owner_id is not None and b.owner_id != caller_owner_id
    }
    owners = {}
    if shared_owner_ids:
        owners = {i.id: i for i in session.execute(
            select(IdentityRow).where(IdentityRow.id.in_(shared_owner_ids))).scalars()}

    def _shared_by(owner_id):
        o = owners.get(owner_id)
        if o is None:
            return SharedByOut(id=str(owner_id), name=str(owner_id)[:8])
        return SharedByOut(id=str(o.id), name=(o.display_name or o.email or str(o.id)[:8]))

    out = []
    for b in brains:
        is_shared = (caller_owner_id is not None and b.owner_id is not None
                     and b.owner_id != caller_owner_id)
        out.append(_to_out(b, shared=is_shared,
                           shared_by=_shared_by(b.owner_id) if is_shared else None))
    return out


@router.get("/brains/{brain_id}", response_model=BrainOut)
def get_one(bid: uuid.UUID = Depends(require_brain("read")),
            session: Session = Depends(get_session),
            ident: Identity = Depends(current_identity)) -> BrainOut:
    # Populate shared/shared_by like list_all does, so a single-brain fetch is CONSISTENT with the
    # dashboard list (a workspace consumer reading get_one shouldn't silently see shared=False on a
    # brain that's actually shared-to-them). require_brain already authorized read access.
    brain = get_brain(session, bid)
    shared, shared_by = _shared_fields(session, brain, _owner_id_for(session, ident))
    return _to_out(brain, shared=shared, shared_by=shared_by)


@router.delete("/brains/{brain_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_brain(bid: uuid.UUID = Depends(require_brain_erase()),
                 session: Session = Depends(get_session),
                 storage=Depends(get_storage_dep)) -> Response:
    """Owner-only DATA ERASURE — the "right to purge". Permanently destroys the brain and ALL its
    content: every child row + inline vector embedding (via DB ON DELETE CASCADE) AND every
    object-storage blob under the brain's prefix `brains/{id}/` — raw uploads, processed markdown, the
    derived-artifact caches (description/genre/contextualize/extraction/plan) and any persisted export
    bundle (brain.json / graph/*.jsonl / wiki/*.md). DESTRUCTIVE + irreversible.

    Authorization (require_brain_erase → authorize_brain_erase): the brain's OWNER or the INSTANCE
    owner (super-admin). A read/write grantee or a stranger is 404'd — a uniform existence-hide for a
    destructive op (stricter than export's 403-for-visible-grantees). A read-only PAT is refused.

    GRANULARITY is BRAIN-LEVEL by design: per-source deletion cannot remove the MERGED knowledge-graph
    vectors a source contributed to (nodes/edges/claims/pages reconcile MANY sources into shared KG rows
    + inline embeddings that are no longer attributable to one source), so true erasure is necessarily
    whole-brain.

    ORDERING (robust to partial failure):
      (a) session.delete(brain) + flush → the DB ON DELETE CASCADE purges ALL brain-scoped child rows
          and their inline Vector() columns atomically. models.py declares NO ORM relationship(), so
          this emits a single DELETE and relies on the DB-level cascade (never a partial ORM sweep).
          usage_events are DELIBERATELY NOT cascaded (brain_id is a bare uuid, not a FK) — metering rows
          carry no customer content and intentionally survive an erasure;
      (b) COMMIT the DB erasure FIRST — it is the authoritative, irreversible purge. Committing here
          (rather than leaning on get_session's post-return commit) closes the window where a late
          commit failure would roll the rows back AFTER the blobs were already deleted (a half-erase);
      (c) best-effort blob purge under the brain's prefix, AFTER the commit — a storage failure can
          therefore never half-erase (rows are already durably gone) and never 500 (the customer
          content is already gone from the DB). See _purge_brain_storage."""
    brain = session.get(Brain, bid)  # exists — require_brain_erase authorized it.
    owner_id = brain.owner_id  # capture BEFORE delete: scopes the shared-blob guard to the SAME owner.
    # (a)+(b): cascade-purge every child row + inline vector, then durably commit BEFORE touching blobs.
    session.delete(brain)
    session.flush()
    session.commit()
    # (c): best-effort prefix purge — NEVER fatal (the authoritative DB erasure already committed).
    try:
        _purge_brain_storage(session, storage, bid, owner_id)
    except Exception as exc:  # noqa: BLE001 — DB erasure already committed; storage cleanup is best-effort.
        log.error("brain %s erasure: storage purge failed (DB purge already committed; manual cleanup "
                  "may be needed): %s", bid, exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _purge_brain_storage(session: Session, storage, bid: uuid.UUID,
                         owner_id: uuid.UUID | None) -> None:
    """Delete EVERY blob under the brain's prefix (`brains/{bid}/`), EXCEPT keys a surviving SAME-OWNER
    Source still references. Enumerating the whole prefix (not just the 3 Source URI columns) is what
    makes this a true right-to-purge: it also removes the derived-artifact caches
    (description/genre/contextualize/extraction/plan — extraction/plan hold verbatim quotes + extracted
    entities/claims) and any persisted export bundle (brain.json / graph/*.jsonl = verbatim passages /
    wiki/*.md), none of which are named by a Source column.

    SHARED-BLOB GUARD, SCOPED TO THE ERASED BRAIN'S OWNER (right-to-purge): copy_brain shares raw/markdown
    URIs VERBATIM and sets the copy's owner_id to the CALLER, while a COPY's storage_uri points UNDER the
    ORIGINAL brain's prefix. So a copy protects a shared key ONLY when it belongs to the SAME owner as the
    erased brain:
      * the erased owner's OWN surviving copy → PROTECT the key (they legitimately still hold a copy);
      * a DIFFERENT owner's copy (e.g. a write-grantee who forked this brain) → do NOT protect it — else
        the erased owner's most sensitive raw bytes would physically survive AND stay readable by the
        forker, defeating erasure. The cross-owner copy's raw ref then dangles (it keeps its own derived
        DB rows) — the correct consequence of the owner's erasure.
    The erased brain's OWN sources are already gone post-commit, so the same-owner query matches exactly
    the sibling/own-copy references. none-mode / NULL owner: NULL == NULL is the implicit operator.
    Best-effort per key: a delete failure is logged LOUD (ERROR) with the key + a final count, and the
    loop continues (one bad blob never blocks the rest); the endpoint still returns 204."""
    from stoa.models import Source
    keys = set(storage.list_prefix(brain_prefix(bid)))
    if not keys:
        return
    # Protect keys a surviving SAME-OWNER source references (join Source → Brain.owner_id; NULL==NULL).
    owner_filter = Brain.owner_id.is_(None) if owner_id is None else (Brain.owner_id == owner_id)
    protected: set[str] = set()
    for su, cu, du in session.execute(
            select(Source.storage_uri, Source.converted_md_uri, Source.denoised_md_uri)
            .join(Brain, Source.brain_id == Brain.id).where(owner_filter)):
        for u in (su, cu, du):
            k = uri_to_key(u) if u else None
            if k in keys:
                protected.add(k)
    failed: list[str] = []
    for k in sorted(keys - protected):
        try:
            storage.delete(k)
        except Exception as exc:  # noqa: BLE001 — best-effort; the DB purge already succeeded.
            failed.append(k)
            log.error("brain %s erasure: blob delete FAILED for %s: %s", bid, k, exc)
    if failed:
        log.error("brain %s erasure: %d blob(s) FAILED to delete (DB purge committed; manual cleanup "
                  "needed): %s", bid, len(failed), failed)


@router.post("/brains/{brain_id}/auto-write", response_model=AutoWriteOut)
def set_auto_write(brain_id: str, body: AutoWriteUpdate, request: Request,
                   session: Session = Depends(get_session),
                   ident: Identity = Depends(require_owner)) -> AutoWriteOut:
    """Flip a brain's MCP auto-write posture. OWNER-ONLY (require_owner → 403 for non-owners): this
    weakens the review gate, so a write-grantee must not be able to set it (the
    future role-based relaxation is out of scope here). The agent can never reach this — it's not an
    MCP tool.

    Three layered guarantees (require_owner alone was insufficient — red-team HIGH):
      * require_owner gates the instance-owner posture (only the operator may weaken the review gate);
      * authorize_brain(..., "write") ADDITIONALLY confines the token scope AND checks the caller
        actually holds write on THIS brain. Without it, a brain-scoped/read-only PAT could flip
        auto_write on an out-of-scope brain, and the owner could flip it on ANOTHER user's brain with
        NO grant (grant_role returns None → 404). It's the same chokepoint put_brain_models / rebuild
        route through (require_brain → authorize_brain).
      * authorize_brain_owner — the per-brain OWNER check for pooled multi-tenant: the
        caller must OWN this brain, not merely hold a WRITE GRANT on it. Without it, an instance-owner
        who was write-granted ANOTHER owner's brain would pass the first two layers and could weaken
        that brain's review gate (a cross-owner escalation). A write-grantee is 403'd here; the brain's
        true owner (and none-mode's implicit owner of the NULL-owner brains) passes → byte-identical
        for single-user/none-mode.
    Ordering: require_owner (403 non-owner) runs as a dependency; authorize_brain then confines
    scope + brain (404 out-of-scope/no-grant, 403 read-only token); authorize_brain_owner then 403s a
    non-owner write-grantee — all before any mutation."""
    try:
        bid = uuid.UUID(brain_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
    authorize_brain(session, request, ident, bid, "write")
    authorize_brain_owner(session, request, ident, bid)
    brain = session.get(Brain, bid)
    if brain is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
    brain.auto_write = bool(body.enabled)
    session.flush()
    return AutoWriteOut(auto_write=brain.auto_write)


@router.post("/brains/{brain_id}/curation-shared", response_model=CurationSharedOut)
def set_curation_shared(brain_id: str, body: CurationSharedUpdate, request: Request,
                        session: Session = Depends(get_session),
                        ident: Identity = Depends(require_owner)) -> CurationSharedOut:
    """Flip a brain's maintenance (lint/prune) sharing posture. OWNER-ONLY (require_owner → 403 for
    non-owners), EXACTLY like set_auto_write: curation_shared weakens the owner-only default so a
    write-grantee may run maintenance, so a write-grantee must not be able to set it themselves. The
    agent can never reach this — it's not an MCP tool (the load-bearing invariant: the flag is settable
    ONLY here, never via a tool param).

    Three layered guarantees (identical to set_auto_write):
      * require_owner gates the instance-owner posture (only the operator may relax the review gate);
      * authorize_brain(..., "write") ADDITIONALLY confines the token scope AND checks the caller holds
        write on THIS brain (a brain-scoped/read-only PAT, or a stranger with no grant, is rejected
        404/403 by grant_role) — the same chokepoint every write route funnels through;
      * authorize_brain_owner — the per-brain OWNER check: a WRITE-grantee (even an
        instance-owner write-granted another owner's brain) is 403'd; only the brain's actual owner (or
        none-mode's implicit owner) may relax the review gate. Byte-identical for single-user/none-mode."""
    try:
        bid = uuid.UUID(brain_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
    authorize_brain(session, request, ident, bid, "write")
    authorize_brain_owner(session, request, ident, bid)
    brain = session.get(Brain, bid)
    if brain is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
    brain.curation_shared = bool(body.enabled)
    session.flush()
    return CurationSharedOut(curation_shared=brain.curation_shared)


@router.post("/brains/{brain_id}/models-shared", response_model=ModelsSharedOut)
def set_models_shared(brain_id: str, body: ModelsSharedUpdate, request: Request,
                      session: Session = Depends(get_session),
                      ident: Identity = Depends(require_owner)) -> ModelsSharedOut:
    """Flip a brain's per-stage model-editing sharing posture. OWNER-ONLY (require_owner → 403 for
    non-owners), EXACTLY like set_curation_shared / set_auto_write: models_shared relaxes the owner-only
    default so a write-grantee may change per-stage inference models, so a write-grantee must not be able
    to set it themselves. The agent can never reach this — it's not an MCP tool (the load-bearing
    invariant: the flag is settable ONLY here, never via a tool param).

    Three layered guarantees (identical to set_curation_shared):
      * require_owner gates the instance-owner posture (only the operator may relax the gate);
      * authorize_brain(..., "write") ADDITIONALLY confines the token scope AND checks the caller holds
        write on THIS brain (a brain-scoped/read-only PAT, or a stranger with no grant, is rejected
        404/403 by grant_role) — the same chokepoint every write route funnels through;
      * authorize_brain_owner — the per-brain OWNER check: a WRITE-grantee (even an
        instance-owner write-granted another owner's brain) is 403'd; only the brain's actual owner (or
        none-mode's implicit owner) may relax the gate. Byte-identical for single-user/none-mode."""
    try:
        bid = uuid.UUID(brain_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
    authorize_brain(session, request, ident, bid, "write")
    authorize_brain_owner(session, request, ident, bid)
    brain = session.get(Brain, bid)
    if brain is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="brain not found")
    brain.models_shared = bool(body.enabled)
    session.flush()
    return ModelsSharedOut(models_shared=brain.models_shared)


class BrainCopyRequest(BaseModel):
    name: str = ""


@router.post("/brains/{brain_id}/copy", response_model=BrainOut,
             status_code=status.HTTP_201_CREATED)
def copy_brain_route(body: BrainCopyRequest,
                     bid: uuid.UUID = Depends(require_brain("write")),
                     session: Session = Depends(get_session),
                     storage=Depends(get_storage_dep), llm=Depends(get_llm_dep),
                     ident: Identity = Depends(current_identity)) -> BrainOut:
    """Duplicate a brain the caller can WRITE into a NEW brain owned by the caller. Deep-copies
    the graph/sources/pages in the DB; raw source bytes are shared (immutable). Then writes the new
    brain's bundle so it's a first-class on-disk brain.

    Requires WRITE (not merely read): copy is a fork of the whole brain into one the caller owns and
    can then /export — so a mere READ-grantee of a shared brain must not be able to duplicate-then-
    walk-off with it (the copy-then-export escalation). Only a trusted write-collaborator (or the
    owner) may fork. A read-grantee is 403'd at the gate; none-mode's implicit owner is unaffected
    (byte-identical single-user)."""
    src = session.get(Brain, bid)
    new = copy_brain(session, bid, name=body.name or f"{src.name} (copy)",
                     owner_id=_owner_id_for(session, ident))
    session.flush()
    # Materialize the new brain's on-disk bundle (best-effort; DB is source of truth for the copy).
    # A storage/embedding hiccup here must NOT fail the copy — the DB deep-copy is the real product
    # and is already complete; the bundle can be regenerated via /export or /rebuild later. This
    # matches the repo's fail-open bundle-hook pattern (export.py: "best-effort ... never fail").
    try:
        export_full(session, storage, new.id, embedding_model_id=llm.embedding_model_id)
    except Exception:
        pass
    return _to_out(new)


_UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._ -]+")


def _safe_download_stem(name: str, fallback: str) -> str:
    """A safe ASCII filename stem from a (user-controlled) brain name for a download header. Keeps
    letters/digits/dot/underscore/space/dash, collapses every other run to a single '_', trims
    leading/trailing separators, and falls back to `fallback` (the brain id) when nothing meaningful
    (no ASCII alphanumeric) remains. Drops CR/LF (Content-Disposition header-injection safe) and path
    separators (never a traversal primitive)."""
    cleaned = _UNSAFE_FILENAME_CHARS.sub("_", (name or "").strip()).strip("._ -")
    return cleaned if re.search(r"[A-Za-z0-9]", cleaned) else fallback


@router.post("/brains/{brain_id}/export", response_model=ExportOut)
def export_brain(format: str = Query("bundle"),
                 bid: uuid.UUID = Depends(require_brain_owner()),
                 session: Session = Depends(get_session),
                 storage=Depends(get_storage_dep), llm=Depends(get_llm_dep)):
    """Export a brain, OWNER-gated (require_brain_owner — a read-grantee AND a write-grantee are 403'd).

    `format`:
      * "bundle" (default) — write-through the portable on-disk bundle; returns the ExportOut counts
        (unchanged behaviour).
      * "zip" — STREAM the full portable bundle (raw originals + processed markdown + wiki pages +
        knowledge-graph JSON) as `application/zip` with `Content-Disposition: attachment;
        filename="<brain>.zip"`, so clicking Export always hands the user a file on THEIR device
        (works local + hosted, unlike the server-disk `bundle` write). SAME owner gate. The archive
        is buffered in memory and returned as a Response (the ExportOut response_model is bypassed).
      * "okf" — STREAM a strictly OKF-v0.2-conformant, WIKI-ONLY bundle (concept pages + index.md +
        log.md, relative-markdown links + provenance frontmatter) as `application/zip` with
        `Content-Disposition: attachment; filename="<brain>-okf.zip"`. SAME owner gate. The serializer
        (stoa.bundle.okf_export) is a pure, brain-scoped DB read — it never touches storage/instance
        settings — so this is the portable, OKF-tool-ready artifact (distinct from the full `zip`).
      * "jsonld" / "rdf" — a JSON-LD serialization of the knowledge graph, typed by the self-building
        canonical vocabulary (schema.org where mapped, a stoa namespace otherwise). Read-only mapping
        over data F already produces; stoa never adopts RDF/OWL/SPARQL internally. Returns the JSON-LD
        document directly (a JSONResponse, so the ExportOut response_model is bypassed for this format)."""
    if format in ("jsonld", "json-ld", "rdf"):
        return JSONResponse(content=graph_to_jsonld(session, bid))
    if format == "zip":
        brain = session.get(Brain, bid)
        data = export_zip_bytes(session, storage, bid, embedding_model_id=llm.embedding_model_id)
        stem = _safe_download_stem(brain.name if brain else "", str(bid))
        return Response(content=data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{stem}.zip"'})
    if format == "okf":
        from stoa.bundle.okf_export import export_okf_zip_bytes
        brain = session.get(Brain, bid)
        data = export_okf_zip_bytes(session, bid)
        stem = _safe_download_stem(brain.name if brain else "", str(bid))
        return Response(content=data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{stem}-okf.zip"'})
    s = export_full(session, storage, bid, embedding_model_id=llm.embedding_model_id)
    return ExportOut(nodes=s.nodes, edges=s.edges, claims=s.claims, sources=s.sources,
                     pages=s.pages, events=s.events, entity_pages_written=s.entity_pages_written)


@router.post("/brains/{brain_id}/rebuild", response_model=ImportOut)
def rebuild_brain(bid: uuid.UUID = Depends(require_brain("write")),
                  session: Session = Depends(get_session),
                  storage=Depends(get_storage_dep), llm=Depends(get_llm_dep),
                  settings=Depends(get_settings_dep)) -> ImportOut:
    # Pass settings so the rebuild re-chunks with the SAME token params as ingest (parity is
    # structural, not relying on Settings() defaults coincidentally matching).
    # We deliberately pass NO tenant_id/owner_id here — import_brain consults the inert
    # import-tenant resolver seam internally (the house pattern: record_answer→resolve_write_tenant,
    # runner→_resolve_job_tenant). By default no resolver is installed → byte-identical (this call is
    # unchanged). An optional deployment layer can install a resolver that arms the rebuild to the
    # brain's OWN tenant so the imported children land walled + queryable. Keeping the route free of
    # tenant plumbing is what makes the default /rebuild byte-identical (no route edit needed for
    # isolation).
    s = import_brain(session, storage, llm, bid, settings=settings)
    return ImportOut(nodes=s.nodes, edges=s.edges, claims=s.claims, sources=s.sources,
                     pages=s.pages, events=s.events, embeddings=s.embeddings, warning=s.warning,
                     history_verified=s.history_verified, history_detail=s.history_detail,
                     history_broken_seq=s.history_broken_seq)


@router.post("/brains/{brain_id}/reembed", status_code=status.HTTP_202_ACCEPTED)
def reembed(body: ReembedRequest, background: BackgroundTasks,
            bid: uuid.UUID = Depends(require_brain("write")),
            session: Session = Depends(get_session),
            session_factory=Depends(get_session_factory_dep),
            settings=Depends(get_settings_dep),
            llm=Depends(get_llm_dep)) -> dict:
    """Queue an atomic re-embed of the whole brain under a new embedder model. The brain's pinned
    embedder is swapped only if/when the job completes; on failure the brain keeps its old vectors."""
    job_id = _create_job(session_factory, brain_id=bid, kind="reembed",
                         job_input={"embed_model_id": body.embed_model_id},
                         max_attempts=settings.ingest_max_attempts)
    # Enqueue seam (default runs inline → add_task during the request, same timing).
    dispatch(lambda: background.add_task(run_reembed_job, session_factory=session_factory,
                                         settings=settings, llm=llm, job_id=job_id, brain_id=bid,
                                         target_model_id=body.embed_model_id),
             job_id=job_id, kind="reembed")
    return {"job_id": str(job_id)}


@router.get("/brains/{brain_id}/models")
def get_brain_models(bid: uuid.UUID = Depends(require_brain("read")),
                     session: Session = Depends(get_session),
                     settings=Depends(get_settings_dep)) -> dict:
    """The brain's per-stage inference models — each a concrete model the brain owns (snapshotted
    from the instance suggestions at creation, then user-editable; no live inherited/overridden
    concept). Each stage reports its model + the provider derived from that id. A stage missing from
    the brain's map (legacy/`fake` brains) falls back to the current instance default. The embedder
    is reported separately (pinned; changed only via re-embed) with its own derived provider."""
    brain = session.get(Brain, bid)
    eff = effective_settings(settings, session)
    instance = resolve_model_config(eff)
    saved = brain.task_model_overrides or {}
    stages = {}
    for task in (Task.DESCRIBE, Task.EXTRACT, Task.RECONCILE, Task.CHAT):
        model = saved.get(task.value) or instance.model_for(task)
        stages[task.value] = {"model": model, "provider": provider_of(model)}
    embed_model = brain.embed_model_id or ""
    reranker = brain.reranker_model_id or ""
    return {
        "stages": stages,
        "embedder": {"model": embed_model, "provider": provider_of(embed_model),
                     "dim": brain.embed_dim},
        "reranker": {"model": reranker, "provider": provider_of(reranker)},
    }


@router.put("/brains/{brain_id}/models")
def put_brain_models(body: BrainModelsUpdate, request: Request,
                     bid: uuid.UUID = Depends(require_brain("write")),
                     session: Session = Depends(get_session),
                     settings=Depends(get_settings_dep),
                     ident: Identity = Depends(current_identity)) -> dict:
    """Set the brain's per-stage inference models. A non-empty value sets that stage's model; an
    empty value drops the stage from the map (it then falls back to the current instance default on
    read — used to clear a stale entry). The `embed` task is ignored here — the embedder is pinned
    and changed only through re-embed. The `reranker` key is intercepted and written to the brain's
    own `reranker_model_id` column (a cross-encoder, not an inference Task) — empty clears it to off;
    it never enters the inference-task map.

    # Owner-share gate: require_brain('write') still guards this (write is required), but on top of
    it a NON-OWNER write-grantee may change models ONLY when the owner opted the brain into
    models_shared (the owner-only /models-shared flag, default FALSE). The brain's owner always passes;
    none-mode's implicit owner (owner_id None → is_brain_owner True) always passes too → byte-identical
    single-user (the gate never touches a self-hoster, whose brains are NULL-owner)."""
    brain = session.get(Brain, bid)
    if not is_brain_owner(session, request, ident, bid) and not brain.models_shared:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=("Only the brain's owner can change models for this brain (the owner hasn't "
                    "shared model control)."))
    # Fail-closed egress-lock (default-off): when the deployment names an inference boundary
    # (STOA_MODEL_ALLOWED_PREFIXES), refuse to PERSIST an off-boundary per-stage model OR reranker —
    # 422 with an actionable message BEFORE any mutation, so an owner/write-grantee can't point this
    # brain's data off-boundary via a model override (the red-team gap). Validated against the RAW
    # deployment settings (not effective_settings): the boundary is an operator control, not a
    # DB-relaxable managed field. Empty allowlist ⇒ this loop is skipped ⇒ byte-identical (any override
    # persists as before). An empty value clears a stage → nothing to send off-boundary → not checked.
    allow = allowed_prefixes(settings)
    if allow:
        for _task, _model in body.overrides.items():
            if not _model:
                continue
            try:
                assert_allowed(_model, allow)
            except EgressLockError as exc:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                    detail=str(exc)) from exc
    current = dict(brain.task_model_overrides or {})
    for task, model in body.overrides.items():
        if task == "reranker":
            brain.reranker_model_id = model or ""    # empty clears → off (own column, not the task map)
            continue
        if task == Task.EMBED.value:
            continue  # embedder changes go through re-embed, never here
        if model:
            current[task] = model
        else:
            current.pop(task, None)  # empty clears the override
    brain.task_model_overrides = current or None
    session.flush()
    return {"ok": True, "overrides": brain.task_model_overrides or {},
            "reranker_model_id": brain.reranker_model_id or ""}
