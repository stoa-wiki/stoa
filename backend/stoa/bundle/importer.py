"""Rebuild Postgres for a brain from its on-disk bundle. Preserves all graph IDs; idempotent
upsert. Re-extraction is NEVER performed — only llm.embed runs. Page bodies are re-derived from
the rebuilt graph (the graph is authoritative); non-derived pages are restored verbatim."""
from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from stoa import events
from stoa.bundle import layout, serialize
from stoa.db import tenant_scope
from stoa.ingest.chunk import chunk_markdown
from stoa.ingest.pages import extract_wikilink_slugs, render_entity_page_from_db, slugify
from stoa.models import Brain, Chunk, Claim, Edge, Event, Identity, Node, Page, Source
from stoa.repository import rebuild_page_links, upsert_page
from stoa.vocab_models import STATUS_APPROVED, STATUS_PROPOSED, EntityType, RelationType

if TYPE_CHECKING:
    from stoa.config import Settings


@dataclass
class ImportSummary:
    nodes: int = 0
    edges: int = 0
    claims: int = 0
    sources: int = 0
    pages: int = 0
    events: int = 0
    entity_types: int = 0
    relation_types: int = 0
    embeddings: int = 0
    warning: str = ""
    # B₁: server-side re-verification of the transferred tamper-evident chain. True IFF the imported
    # brain's sealed Event chain recomputes intact — a doctored bundle (an edited field, a deleted
    # middle row → gap, a reordered/duplicated seq) lands False. Recomputed server-side; the
    # client-supplied hashes are NEVER trusted. NOT authenticated: a party who controls the WHOLE bundle
    # can re-seal the entire chain from scratch (a coordinated re-chain recomputes clean) — that residual
    # needs a signed head (future/managed). See stoa.events for the full threat model.
    history_verified: bool = True
    history_detail: str = ""
    history_broken_seq: int | None = None


def _read(storage, key: str) -> bytes:
    try:
        return storage.get(key)
    except KeyError:
        return b""


def _upsert(session: Session, model, pk: uuid.UUID, kwargs: dict):
    """Update the row by id in place, or insert it. Preserves the id (lossless round-trip)."""
    obj = session.get(model, pk)
    if obj is None:
        obj = model(**kwargs)
        session.add(obj)
    else:
        for k, v in kwargs.items():
            if k != "id":
                setattr(obj, k, v)
    return obj


def _vocab_in_brain(session: Session, model, id_: "uuid.UUID | None", brain_id: uuid.UUID) -> bool:
    """SECURITY (bundle-import trust boundary): a vocab FK (canonical_type_id / merged_into_id /
    canonical_relation_id / a domain_type_ids element) resolves ONLY when its target vocab row exists AND
    belongs to the brain being imported. session.get resolves by PK across ALL brains, so this
    `target.brain_id == brain_id` check is the guard that stops a crafted bundle from pointing an imported
    row's FK at ANOTHER brain's vocab row — the exact shape of the claims-pass cross-brain guard."""
    if id_ is None:
        return False
    row = session.get(model, id_)
    return row is not None and row.brain_id == brain_id


def _scoped_vocab_fk(session: Session, model, id_: "uuid.UUID | None",
                     brain_id: uuid.UUID) -> "uuid.UUID | None":
    """The brain-scoped value for a node/edge canonical FK: the id when it resolves within THIS brain,
    else None (a foreign/dangling FK is NULLed — reads fall back to the raw type/relation)."""
    return id_ if _vocab_in_brain(session, model, id_, brain_id) else None


def _require_vocab_fields(rec: dict) -> None:
    """Import hardening (B/F2): a bundle vocab record is UNTRUSTED. Reject a malformed record (not
    a dict, or missing the required `id`/`canonical_label`, or a non-uuid `id`) with a clean 'invalid
    bundle' error — never a raw KeyError / ValueError / DB 500 leaking out of the import path."""
    if not isinstance(rec, dict) or not rec.get("id") or not rec.get("canonical_label"):
        raise ValueError("invalid bundle: vocab record missing required 'id'/'canonical_label'")
    try:
        uuid.UUID(str(rec["id"]))
    except (ValueError, AttributeError, TypeError) as e:
        raise ValueError(f"invalid bundle: vocab record has a malformed id {rec.get('id')!r}") from e


def _harden_imported_vocab(kw: dict) -> None:
    """Import trust boundary (B/F1 + B/F3): a bundle carries attacker-AUTHORABLE vocab behaviour
    (same trust class as its data). Neutralize the two channels an untrusted bundle could weaponize:
      (a) DEMOTE an imported `approved` type to `proposed` (leave seed/proposed/merged as-is) — only seed
          + LOCALLY-owner-curated vocab may feed the ingest shortlist / carry auto-alias priority, so a
          bundle can't plant an auto-aliasing / shortlist-feeding approved type.
      (b) CLEAR bundle-supplied aliases (import as []) — aliases re-learn locally, so an attacker-planted
          alias can't silently auto-fold the brain's future honest ingests onto the planted type.

    FORWARD-LOOKING FOLLOW-UP (not a current defect — OSS sets `approved` NOWHERE today): once an
    approve-type curation flow lands (owner-blessed `approved` vocab), add a "trusted same-instance
    rebuild" carve-out here so a brain's OWN `/rebuild` (re-importing its own bundle) does NOT demote the
    owner's own curation `approved`→`proposed`. Scope it strictly to a trusted same-instance re-import
    (never a foreign cross-instance bundle, which must still be demoted)."""
    if kw.get("status") == STATUS_APPROVED:
        kw["status"] = STATUS_PROPOSED
    kw["aliases"] = []


# --- Import-tenant resolver seam ---------------------------------------------------------------
# An inert, no-op-default seam (mirrors set_write_tenant_resolver / set_job_tenant_resolver): the
# engine ships it None; an external layer can install a resolver that maps a brain_id → the brain's
# OWN (tenant_id, owner_id) — derived from its owner — so a /rebuild re-stamps the imported CHILD
# rows to the brain's existing tenant. Consulted by import_brain ONLY when the caller passes neither
# tenant_id nor owner_id. Default None → import_brain resolves to (None, None) → tenant_scope(None)
# is a no-op → BYTE-IDENTICAL single-user (the engine never installs a resolver; no extra DB read
# happens — the consult short-circuits on the None global).
_import_tenant_resolver: "Callable[[Session, uuid.UUID], tuple[uuid.UUID | None, uuid.UUID | None] | None] | None" = None


def set_import_tenant_resolver(
        fn: "Callable[[Session, uuid.UUID], tuple[uuid.UUID | None, uuid.UUID | None] | None] | None") -> None:
    """Install (or clear, with fn=None) the import-tenant resolver. An external layer can install a
    resolver that returns a brain's OWN (tenant_id, owner_id) so a /rebuild re-stamps its imported
    children to the brain's existing tenant (never the caller's); the default None keeps the engine
    a no-op (byte-identical self-host)."""
    global _import_tenant_resolver
    _import_tenant_resolver = fn


def _resolve_import_tenant(session: Session, brain_id: uuid.UUID):
    """Consult the installed import-tenant resolver, or None when none is installed. No resolver
    (self-host) → None WITHOUT touching the session (no extra DB roundtrip → byte-identical).
    The resolver owns its own fail-closed policy (a strict resolver raises on an underivable brain
    rather than returning a bogus tenant)."""
    r = _import_tenant_resolver
    return r(session, brain_id) if r is not None else None


def import_brain(session: Session, storage, llm, brain_id: uuid.UUID,
                 settings: "Settings | None" = None, *,
                 tenant_id: "uuid.UUID | None" = None,
                 owner_id: "uuid.UUID | None" = None) -> ImportSummary:
    """Rebuild a brain's Postgres rows from its on-disk bundle (see the module docstring).

    Tenant/owner stamp (default None → byte-identical self-host; an external layer passes real values):
    the whole body's writes run inside `tenant_scope(session, tenant_id)`. With no tenant `tenant_scope(None)`
    is a no-op; with tenant isolation active it arms the current-tenant GUC so the `before_flush` stamper
    stamps every Tier-3 CHILD row (Source/Node/Edge/Claim/Event/Chunk/Page/PageLink) to `tenant_id`.

    RT-1 (the load-bearing gap): the Brain row is TIER-2 — the before_flush stamper SKIPS it (it only
    auto-stamps Tier-3 children). So the Brain row's `owner_id` (AUTHORITATIVE — a brain's tenant is
    resolved via `brain.owner_id → identities[owner_id].tenant_id`) AND `tenant_id`
    (denormalized fallback) are set EXPLICITLY here, never via the child stamper. Setting `owner_id`
    is the load-bearing part (a brain with owner_id NULL is orphaned/unqueryable under tenant isolation).

    RT-7 (fail-closed re-import): re-importing over an EXISTING brain must NOT clobber its
    owner_id/tenant_id to a different tenant — so, mirroring the auto_write / embed_model_id
    "never clobber an existing brain" guards below, owner_id/tenant_id are stamped ONLY when the brain
    is FRESH (`existing is None`); an existing brain keeps its current owner/tenant.
    """
    # The chunk-sizing params come from settings so an offline rebuild re-derives the SAME chunks
    # as the original ingest (pipeline). Callers thread their own settings (CLI + API rebuild);
    # Settings() is the fallback for a caller with none in scope, and it re-reads the same STOA_
    # env a deployment uses — so parity holds even under chunk-param env overrides.
    from stoa.config import Settings
    settings = settings or Settings()
    # Both-or-neither contract: tenant_id + owner_id are stamped as a PAIR (owner_id authoritative
    # for tenant resolution, tenant_id the denormalized fallback). A one-sided call would land a
    # half-resolved brain (tenant set / owner None, or vice versa) — inconsistent stamping. No caller
    # does this today (a tenant layer passes both via the resolver; self-host passes neither), but make
    # the implicit contract explicit so a future caller fails loud, not silently.
    if (tenant_id is None) != (owner_id is None):
        raise ValueError(
            "import_brain: tenant_id and owner_id must be passed together (both or neither) — a "
            "half-resolved (tenant, owner) pair would stamp a brain inconsistently.")
    # When the caller passes NEITHER tenant_id nor owner_id (the /rebuild + CLI default), consult
    # the installed import-tenant resolver — the house seam pattern (record_answer→resolve_write_tenant,
    # runner→_resolve_job_tenant consult their installed hooks internally). With no resolver
    # installed → (None, None) → the whole path is byte-identical (no extra DB read). With one installed the
    # resolver returns the brain's OWN (tenant_id, owner_id) (derived from its owner) so a /rebuild
    # re-stamps its imported children to the brain's existing tenant. An explicit caller (the tests /
    # a future genuine-new import) passes tenant_id/owner_id and bypasses the resolver.
    if tenant_id is None and owner_id is None:
        resolved = _resolve_import_tenant(session, brain_id)
        if resolved is not None:
            tenant_id, owner_id = resolved
    with tenant_scope(session, tenant_id):
        return _import_brain_body(session, storage, llm, brain_id, settings,
                                  tenant_id=tenant_id, owner_id=owner_id)


def _import_brain_body(session: Session, storage, llm, brain_id: uuid.UUID,
                       settings: "Settings", *,
                       tenant_id: "uuid.UUID | None",
                       owner_id: "uuid.UUID | None") -> ImportSummary:
    # Expire the identity map so that any stale (cascade-deleted) instances are cleared from
    # SQLAlchemy's unit-of-work before we start re-inserting rows with the same PKs. Without
    # this a "delete brain; flush; import_brain" sequence triggers StaleDataError / identity
    # map conflicts because session.get() returns deleted objects from the in-memory cache.
    session.expire_all()
    manifest = json.loads(_read(storage, layout.brain_json_key(brain_id)) or b"{}")
    if not manifest:
        raise ValueError(f"no bundle found for brain {brain_id} (missing brain.json)")
    if manifest.get("schema_version") != layout.SCHEMA_VERSION:
        raise ValueError(f"unsupported bundle schema_version {manifest.get('schema_version')}")

    # --- brain (preserve id) ---
    # brain_kwargs carries ONLY the pk unconditionally; every manifest-provided Brain field lives
    # behind the `existing is None` create-only guard below (the D4 invariant). An EXISTING brain
    # (a /rebuild) therefore emits NO `UPDATE brains` for those columns — see the guard comment.
    bmeta = manifest["brain"]
    brain_kwargs = {"id": brain_id}
    existing = session.get(Brain, brain_id)
    # SECURITY + restricted-role outage guard: the manifest is UNTRUSTED
    # input (cross-instance import, restore-from-backup, the /rebuild route) and can DRIFT from the
    # DB. An untrusted, possibly-stale manifest must never overwrite an existing brain's fields
    # without owner action, so ALL manifest-provided Brain fields are set ONLY for a truly FRESH
    # brain (no existing row — a genuine owner re-import onto a fresh DB):
    #   * auto_write — the MCP write-posture gate (True = agent writes auto-commit; default False =
    #     queue for human review); the untrusted party must not RAISE an existing brain's posture.
    #   * name/description/conventions/created_at — an EXISTING brain KEEPS its current values, so a
    #     /rebuild from an OLDER/drifted bundle can't silently revert an owner's rename. This also
    #     fixes a restricted-role outage AT ITS SOURCE: when the `stoa_app` role has SELECT-only on
    #     `brains` (no UPDATE by roles.py design), a drifted /rebuild that emitted `UPDATE brains` would
    #     be permission-denied → a fail-closed rebuild outage. No UPDATE for these columns → no denial.
    #   * owner_id/tenant_id — see RT-1/RT-7 below.
    # Mirrors the embed_model_id "never clobber an existing pin" rule below (D4 invariant): the
    # untrusted party must not clobber/elevate/reassign an existing brain's identity.
    if existing is None:
        brain_kwargs["name"] = bmeta["name"]
        brain_kwargs["description"] = bmeta.get("description", "")
        brain_kwargs["conventions"] = bmeta.get("conventions", "")
        if bmeta.get("created_at"):
            brain_kwargs["created_at"] = datetime.fromisoformat(bmeta["created_at"])
        brain_kwargs["auto_write"] = bool(bmeta.get("auto_write", False))
        # curation_shared — the maintenance sharing posture (True = a write-grantee may run
        # lint/prune; default False = owner-only). Same untrusted-manifest rule as auto_write: only a
        # FRESH brain takes it, so a drifted /rebuild can never RAISE an existing brain's posture.
        brain_kwargs["curation_shared"] = bool(bmeta.get("curation_shared", False))
        # RT-1/RT-7: stamp the Tier-2 Brain row's owner/tenant EXPLICITLY (the before_flush stamper
        # skips Tier-2). owner_id is authoritative for tenant resolution; tenant_id is the
        # denormalized fallback. Both default None on self-host → byte-identical. ONLY a FRESH brain
        # (existing is None) takes these — an EXISTING brain KEEPS its owner/tenant, so a re-import
        # armed as a different tenant can never reassign it (mirrors the auto_write guard above).
        brain_kwargs["owner_id"] = owner_id
        brain_kwargs["tenant_id"] = tenant_id
    # Restore the pinned embedder from the manifest for a FRESH brain (cross-instance / fresh-DB
    # import) so the bundle's embedder identity is preserved. An EXISTING brain keeps its current
    # pin (it's the brain's identity; the bundle may predate a re-embed) — never clobber it.
    emb = manifest.get("embedding") or {}
    if (existing is None or not existing.embed_model_id) and emb.get("model_id"):
        brain_kwargs["embed_model_id"] = emb["model_id"]
        brain_kwargs["embed_dim"] = emb.get("dim")
    # SECURITY (import trust boundary) + portability: NEVER trust a bundle-supplied calibration. On a
    # FRESH import (existing is None — an INSERT, so no restricted-role UPDATE on `brains`), RE-DERIVE the
    # per-embedder knobs for the IMPORTING brain's embedder via resolve_calibration (table-first, else a
    # probe). This closes the trust hole (a crafted bundle can't plant suggest_sim=0.99 to suppress all
    # merges, or contradiction_max_distance=0.0 to skip all contradiction checks — the manifest field is
    # simply never read) AND lands the correct knobs wherever the brain ends up, even on a different
    # embedder. The probe is gated to a real (non-`fake`) provider so a hash embedder never derives
    # nonsense; a failure/unknown embedder leaves NULL → global Settings fallback. An EXISTING brain
    # keeps its current calibration (mirrors the embed_model_id "never clobber an existing pin" rule).
    if existing is None:
        from stoa.calibration import resolve_calibration
        imported_model = brain_kwargs.get("embed_model_id") or ""
        calib = None
        if imported_model:
            try:
                calib = resolve_calibration(
                    imported_model, llm.for_embedder(imported_model).embed,
                    allow_probe=(settings.llm_provider != "fake"))
            except Exception:  # noqa: BLE001 — best-effort; import must never crash on calibration
                calib = None
        brain_kwargs["calibrated_thresholds"] = calib
    _upsert(session, Brain, brain_id, brain_kwargs)
    session.flush()

    from stoa.providers.embedder import BrainEmbedder
    brain_obj = session.get(Brain, brain_id)
    embedder = BrainEmbedder(llm, brain_obj)
    warning = ""
    stamp = (manifest.get("embedding") or {}).get("model_id")
    active = brain_obj.embed_model_id or llm.embedding_model_id
    if stamp and stamp != active:
        warning = (f"bundle embeddings were for '{stamp}' but this brain's embedder is "
                   f"'{active}'; re-embedding under the brain's model.")

    # --- sources (before nodes/edges/claims that reference them) ---
    src_recs = serialize.load_jsonl(_read(storage, layout.graph_key(brain_id, "sources")))
    for rec in src_recs:
        kw = serialize.record_to_source_kwargs(rec, storage)
        _upsert(session, Source, uuid.UUID(rec["id"]), {"brain_id": brain_id, **kw})
    session.flush()

    embeddings = 0

    # --- entity_type / relation_type (F4): the self-building vocabulary rides the bundle ---
    # Imported BEFORE nodes/edges: node.canonical_type_id → entity_type.id and
    # edge.canonical_relation_id → relation_type.id are real DB FKs, so the vocab rows must exist first.
    # The manifest is UNTRUSTED (cross-instance import / restore-from-backup / the /rebuild route); every
    # vocab FK is BRAIN-SCOPED, mirroring the claims self-FK + events collision guards:
    #   * COLLISION: _upsert resolves by PK across ALL brains, so a crafted vocab id colliding with a
    #     DIFFERENT brain's vocab row would rewrite (+ re-parent) it. Skip any id already under another
    #     brain — a cross-brain collision must not touch the other brain's row (mirrors the events pass).
    #   * merged_into_id is a self-FK the DB does NOT brain-scope → insert NULL, wire in pass 2, linking
    #     ONLY when the target resolves within THIS brain (else leave NULL) — mirrors claims contradicts.
    #   * domain_type_ids/range_type_ids are bare-uuid arrays → keep only ids resolving to THIS brain's
    #     entity types (drop cross-brain refs).
    #   * embeddings are NEVER trusted from the bundle — re-derived from "label: definition" under the
    #     brain's embedder (one embedding space; a foreign vector would poison the pgvector band-match).
    #   * AUTHORABLE VOCAB BEHAVIOUR (import hardening): a bundle carries attacker-authorable vocab, same trust
    #     class as its data. `_harden_imported_vocab` DEMOTES an imported `approved` type to `proposed`
    #     (so it can't feed the shortlist / carry auto-alias priority) and CLEARS bundle-supplied aliases
    #     (re-learned locally), and `_require_vocab_fields` rejects a malformed record cleanly.
    #     The label→prompt injection channel is closed downstream at extraction (ingest/extract.py).
    # A legacy bundle has no vocab files → _read returns b"" → load_jsonl([]) → these no-op.
    et_recs = serialize.load_jsonl(_read(storage, layout.graph_key(brain_id, "entity_types")))
    for rec in et_recs:
        _require_vocab_fields(rec)    # clean rejection of a malformed record (no raw KeyError)
        tid = uuid.UUID(rec["id"])
        existing_et = session.get(EntityType, tid)
        if existing_et is not None and existing_et.brain_id != brain_id:
            continue   # cross-brain id collision — never touch the foreign brain's row
        kw = serialize.record_to_entity_type_kwargs(rec)
        kw["merged_into_id"] = None   # self-FK wired (brain-scoped) in pass 2 below
        _harden_imported_vocab(kw)    # demote approved→proposed + clear bundle-supplied aliases
        t = _upsert(session, EntityType, tid, {"brain_id": brain_id, **kw})
        t.embedding = embedder.embed(f"{t.canonical_label}: {t.definition or ''}"); embeddings += 1
    session.flush()

    rt_recs = serialize.load_jsonl(_read(storage, layout.graph_key(brain_id, "relation_types")))
    for rec in rt_recs:
        _require_vocab_fields(rec)      # clean rejection of a malformed record (no raw KeyError)
        tid = uuid.UUID(rec["id"])
        existing_rt = session.get(RelationType, tid)
        if existing_rt is not None and existing_rt.brain_id != brain_id:
            continue   # cross-brain id collision — never touch the foreign brain's row
        kw = serialize.record_to_relation_type_kwargs(rec)
        kw["merged_into_id"] = None     # self-FK wired below
        kw["domain_type_ids"] = None    # endpoint arrays scoped below
        kw["range_type_ids"] = None
        _harden_imported_vocab(kw)      # demote approved→proposed + clear bundle-supplied aliases
        t = _upsert(session, RelationType, tid, {"brain_id": brain_id, **kw})
        t.embedding = embedder.embed(f"{t.canonical_label}: {t.definition or ''}"); embeddings += 1
    session.flush()

    # pass 2 — wire the self-FK merged_into_id (brain-scoped) + scope relation endpoint arrays.
    for rec in et_recs:
        t = session.get(EntityType, uuid.UUID(rec["id"]))
        if t is None or t.brain_id != brain_id:
            continue   # a skipped (collided) id — don't touch a foreign row
        mid = rec.get("merged_into_id")
        if mid and _vocab_in_brain(session, EntityType, uuid.UUID(mid), brain_id):
            t.merged_into_id = uuid.UUID(mid)
    for rec in rt_recs:
        t = session.get(RelationType, uuid.UUID(rec["id"]))
        if t is None or t.brain_id != brain_id:
            continue
        mid = rec.get("merged_into_id")
        if mid and _vocab_in_brain(session, RelationType, uuid.UUID(mid), brain_id):
            t.merged_into_id = uuid.UUID(mid)
        for field, raw in (("domain_type_ids", rec.get("domain_type_ids")),
                           ("range_type_ids", rec.get("range_type_ids"))):
            if raw:
                kept = [uuid.UUID(x) for x in raw
                        if _vocab_in_brain(session, EntityType, uuid.UUID(x), brain_id)]
                setattr(t, field, kept or None)   # drop cross-brain endpoint refs; [] → NULL
    session.flush()

    # --- nodes (+ embed name+summary) ---
    # canonical_type_id is BRAIN-SCOPED here (the vocab rows already exist above): a crafted bundle that
    # points a node's canonical type at ANOTHER brain's vocab row is NULLed (reads fall back to raw type).
    node_recs = serialize.load_jsonl(_read(storage, layout.graph_key(brain_id, "nodes")))
    for rec in node_recs:
        kw = serialize.record_to_node_kwargs(rec)
        kw["canonical_type_id"] = _scoped_vocab_fk(session, EntityType,
                                                   kw.get("canonical_type_id"), brain_id)
        node = _upsert(session, Node, kw["id"], {"brain_id": brain_id, **kw})
        node.embedding = embedder.embed((node.name or "") + " " + (node.summary or "")); embeddings += 1
    session.flush()

    # --- edges ---
    edge_recs = serialize.load_jsonl(_read(storage, layout.graph_key(brain_id, "edges")))
    for rec in edge_recs:
        kw = serialize.record_to_edge_kwargs(rec)
        kw["canonical_relation_id"] = _scoped_vocab_fk(session, RelationType,
                                                       kw.get("canonical_relation_id"), brain_id)
        _upsert(session, Edge, kw["id"], {"brain_id": brain_id, **kw})
    session.flush()

    # --- claims: insert self-FKs (contradicts + superseded_by) NULL first, wire in a 2nd pass ---
    # Both point at sibling claims, so any import order can dangle the FK — insert NULL, then set once
    # every row exists.
    claim_recs = serialize.load_jsonl(_read(storage, layout.graph_key(brain_id, "claims")))
    for rec in claim_recs:
        kw = serialize.record_to_claim_kwargs(rec)
        kw["contradicts"] = None      # self-FK wired in pass 2 below
        kw["superseded_by"] = None    # self-FK wired in pass 2 below
        # chunk_id is BRAIN-SCOPED to NULL here (record_to_claim_kwargs omits it).
        # Chunks are a re-derived cache rebuilt below with FRESH ids (chunk ids are never referenced
        # across the bundle), so a bundle-carried chunk_id would dangle at a stale/foreign chunk. The
        # portable provenance (source_quote + the char offsets, which stay valid against the
        # deterministically re-derived chunk text) + the source_verified faithfulness verdict DO travel.
        _upsert(session, Claim, kw["id"], {"brain_id": brain_id, **kw})
    session.flush()
    # SECURITY (bundle-import trust boundary): contradicts + superseded_by are BOTH self-FKs the DB
    # does NOT brain-scope (each references claims.id — ANY claim). The manifest is UNTRUSTED
    # (cross-instance import / restore-from-backup / the /rebuild route), so a crafted bundle could name
    # a DIFFERENT brain's claim id in either field and cross-link the imported claim into a foreign
    # brain's graph. Wire each link ONLY when the resolved target belongs to the SAME brain being
    # imported; otherwise leave it NULL (a cross-brain or missing target must not link). session.get
    # resolves by PK across ALL brains, so the `target.brain_id == brain_id` scope is the guard.
    for rec in claim_recs:
        if rec.get("contradicts"):
            c = session.get(Claim, uuid.UUID(rec["id"]))
            target = session.get(Claim, uuid.UUID(rec["contradicts"]))
            if c is not None and target is not None and target.brain_id == brain_id:
                c.contradicts = target.id
        if rec.get("superseded_by"):
            c = session.get(Claim, uuid.UUID(rec["id"]))
            target = session.get(Claim, uuid.UUID(rec["superseded_by"]))
            if c is not None and target is not None and target.brain_id == brain_id:
                c.superseded_by = target.id
    session.flush()

    # --- events ---
    # SECURITY (bundle-import trust boundary): actor_id (WHO curated) rides the bundle so attribution
    # travels with the brain, but the manifest is UNTRUSTED (cross-instance import / restore-from-backup
    # / the /rebuild route). Honoring a bundle-provided actor_id VERBATIM would let a crafted bundle name
    # a real local identity as the actor of a decision they never made, AND leave an honest transfer's
    # foreign-instance actor DANGLING. So keep actor_id ONLY when it resolves to an EXISTING local
    # identities row; otherwise NULL it ("unattributed"). This is the "opaque/inert on import" contract
    # serialize.py promises. One batched membership check (no per-row query). Residual by design: a
    # bundle naming a GENUINE local identity is kept — there is no on-import record of who "legitimately"
    # acted, so local-identity membership is the defensible line (operator-trust, not a client hole).
    event_recs = serialize.load_jsonl(_read(storage, layout.graph_key(brain_id, "events")))
    event_kwargs = [serialize.record_to_event_kwargs(rec) for rec in event_recs]
    candidate_actor_ids = {kw["actor_id"] for kw in event_kwargs if kw.get("actor_id") is not None}
    local_actor_ids = set(session.execute(
        select(Identity.id).where(Identity.id.in_(candidate_actor_ids))
    ).scalars()) if candidate_actor_ids else set()
    for kw in event_kwargs:
        if kw.get("actor_id") is not None and kw["actor_id"] not in local_actor_ids:
            kw["actor_id"] = None   # a non-local (foreign / invented) actor is dropped, not honored
        # SECURITY (bundle-import trust boundary): _upsert resolves the row by PK across ALL brains, so
        # a crafted bundle whose event id collides with ANOTHER brain's event id would otherwise rewrite
        # (and even re-parent, via brain_id) that foreign row. Mirror the claims pass's
        # `target.brain_id == brain_id` guard: skip any id that already exists under a DIFFERENT brain —
        # a cross-brain collision must not touch the other brain's row.
        existing_ev = session.get(Event, kw["id"])
        if existing_ev is not None and existing_ev.brain_id != brain_id:
            continue
        # B₁: insert the bundle row VERBATIM. The before_flush seal backstop (stoa.events) would
        # otherwise re-seal any NEW Event whose seq is NULL — which, for a bundle's LEGACY (pre-seal)
        # rows, both fabricates import-time seqs AND, on a MIXED brain (legacy + sealed), assigns seq 0
        # to a legacy row, colliding with the bundle's own sealed genesis → IntegrityError on
        # uq_events_brain_seq (a fail-closed /rebuild + transfer crash). Marking the imported object
        # tells the backstop to leave it EXACTLY as supplied: sealed rows keep their transferred
        # seq/prev_hash/entry_hash; legacy rows STAY seq=NULL. The row still travels the normal ORM
        # unit-of-work (so the Tier-3 tenant stamper still stamps it) — only the SEAL step is skipped.
        ev = _upsert(session, Event, kw["id"], {"brain_id": brain_id, **kw})
        setattr(ev, events.IMPORTED_VERBATIM_ATTR, True)
    session.flush()

    # --- re-chunk + re-embed (delete-then-insert per source; chunk ids are not referenced) ---
    # Load stored blurbs from the optional chunks.jsonl (written by export_full).
    # _read returns b"" for a missing key; load_jsonl(b"") returns [] — so an old bundle
    # without chunks.jsonl silently degrades to non-contextual rebuild (backcompat).
    from stoa.ingest.contextualize import build_context_block, build_embed_text
    blurb_recs = serialize.load_jsonl(_read(storage, layout.graph_key(brain_id, "chunks")))
    blurbs: dict[tuple[str, int], str] = {
        (r["source_id"], r["ordinal"]): r.get("context", "") for r in blurb_recs
    }

    for src in session.execute(select(Source).where(Source.brain_id == brain_id)).scalars():
        key = layout.uri_to_key(src.denoised_md_uri if (src.denoise_enabled and src.denoised_md_uri)
                                else src.converted_md_uri)
        if not key:
            continue
        markdown = _read(storage, key).decode("utf-8")
        if not markdown:
            continue
        session.execute(delete(Chunk).where(Chunk.source_id == src.id))
        for ct in chunk_markdown(markdown, target_tokens=settings.chunk_target_tokens,
                                 overlap_tokens=settings.chunk_overlap_tokens,
                                 model_id=active):
            blurb = blurbs.get((str(src.id), ct.ordinal), "")
            context_block = build_context_block(
                doc_title=src.title or "", section=ct.section,
                doc_description=src.description or "", blurb=blurb)
            embed_text = build_embed_text(context_block=context_block, text=ct.text)
            session.add(Chunk(brain_id=brain_id, source_id=src.id, text=ct.text,
                              ordinal=ct.ordinal,
                              context=(blurb or None),
                              embed_text=embed_text,
                              embedding=embedder.embed(embed_text))); embeddings += 1
    session.flush()

    # --- re-derive entity pages from the rebuilt graph + restore non-derived pages ---
    upserted: list[Page] = []
    for node in session.execute(select(Node).where(Node.brain_id == brain_id)).scalars():
        body = render_entity_page_from_db(session, node)
        page = upsert_page(session, brain_id, path=f"entities/{slugify(node.name)}.md",
                           kind="entity", body=body, embedding=embedder.embed(body)); embeddings += 1
        upserted.append(page)
    page_recs = serialize.load_jsonl(_read(storage, layout.graph_key(brain_id, "pages")))
    for rec in page_recs:
        if rec.get("kind") in layout.DERIVED_PAGE_KINDS:
            continue
        body = rec.get("body", "")
        page = upsert_page(session, brain_id, path=rec["path"], kind=rec["kind"],
                           body=body, embedding=embedder.embed(body)); embeddings += 1
        upserted.append(page)
    session.flush()
    for page in upserted:
        rebuild_page_links(session, brain_id, page, extract_wikilink_slugs(page.body))
    session.flush()

    # B₁: re-verify the transferred tamper-evident chain SERVER-SIDE. The bundle's seq/prev_hash/
    # entry_hash were stored verbatim above; verify_chain recomputes each entry_hash from the stored
    # content and checks the linkage + seq contiguity — so a doctored event (edited field, deleted/
    # reordered row, or a forged-but-plausible per-row hash) surfaces as a broken link. Client-supplied
    # hashes are NEVER taken on trust; the verdict is recorded on the summary for the caller/UI.
    from stoa.events import verify_chain
    history = verify_chain(session, brain_id)
    history_ok = history.ok
    history_detail = history.detail

    # B₁: tail-truncation guard. verify_chain confirms the sealed segment is a contiguous
    # prefix 0..k, but a contiguous PREFIX still verifies OK when the NEWEST events were dropped — the
    # seal alone cannot detect a truncated tail (see the residuals documented in stoa.events). The
    # export manifest records the total event count, so a short imported-record count folds into the
    # verdict. This catches ACCIDENTAL truncation / partial transfer; a deliberate adversary who
    # controls the bundle could also rewrite the manifest count, so it does NOT close the truncation
    # residual against a determined attacker (documented, not silently claimed). The count is total
    # (sealed + pre-seal legacy), matched against len(event_recs) (also total) — so it never
    # false-positives on a legit bundle carrying legacy rows.
    expected_events = (manifest.get("counts") or {}).get("events")
    if expected_events is not None and len(event_recs) != expected_events:
        if history_ok:  # verify_chain was clean; the count mismatch is the sole tamper signal
            history_detail = (f"bundle event count mismatch: {len(event_recs)} event(s) present but "
                              f"the manifest recorded {expected_events} — the newest events may have "
                              f"been truncated")
        history_ok = False

    return ImportSummary(nodes=len(node_recs), edges=len(edge_recs), claims=len(claim_recs),
                         sources=len(src_recs), pages=len(upserted), events=len(event_recs),
                         entity_types=len(et_recs), relation_types=len(rt_recs),
                         embeddings=embeddings, warning=warning,
                         history_verified=history_ok, history_detail=history_detail,
                         history_broken_seq=history.broken_seq)
