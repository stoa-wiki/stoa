"""Lossless ORM-row ↔ JSON-record codecs for the graph layer + a JSONL codec. Pure: no DB
session, no LLM, no storage. Embeddings are NEVER serialized (they are a rebuildable cache).
Nullable FKs serialize as explicit null so import can distinguish 'intentionally absent'."""
from __future__ import annotations

import json
import uuid
from datetime import datetime

from stoa.bundle.layout import key_for, uri_to_key
from stoa.models import Chunk, Claim, Edge, Event, Node, Page, Source
from stoa.vocab_models import EntityType, RelationType


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _uid(value: str | None) -> uuid.UUID | None:
    return uuid.UUID(value) if value else None


# --- Node ---
# canonical_type_id (F4) is the node's canonical entity-type FK. It rides the bundle so the
# self-building vocabulary travels, but the importer BRAIN-SCOPES it (a crafted bundle must not point a
# node's canonical type at ANOTHER brain's vocab row) — a foreign/dangling FK is NULLed on import (reads
# fall back to the raw `type`). See importer.py.
def node_to_record(n: Node) -> dict:
    return {"id": str(n.id), "type": n.type, "name": n.name,
            "aliases": list(n.aliases or []), "summary": n.summary or "",
            "canonical_type_id": str(n.canonical_type_id) if n.canonical_type_id else None}


def record_to_node_kwargs(rec: dict) -> dict:
    return {"id": uuid.UUID(rec["id"]), "type": rec.get("type", "entity"), "name": rec["name"],
            "aliases": list(rec.get("aliases") or []), "summary": rec.get("summary", ""),
            "canonical_type_id": _uid(rec.get("canonical_type_id"))}


# --- Edge ---
def edge_to_record(e: Edge) -> dict:
    return {"id": str(e.id), "src_node_id": str(e.src_node_id), "dst_node_id": str(e.dst_node_id),
            "relation": e.relation, "weight": e.weight,
            "source_id": str(e.source_id) if e.source_id else None,
            "canonical_relation_id": str(e.canonical_relation_id) if e.canonical_relation_id else None,
            "created_at": _iso(e.created_at)}


def record_to_edge_kwargs(rec: dict) -> dict:
    return {"id": uuid.UUID(rec["id"]), "src_node_id": uuid.UUID(rec["src_node_id"]),
            "dst_node_id": uuid.UUID(rec["dst_node_id"]), "relation": rec["relation"],
            "weight": rec.get("weight", 1.0), "source_id": _uid(rec.get("source_id")),
            "canonical_relation_id": _uid(rec.get("canonical_relation_id")),
            "created_at": _dt(rec.get("created_at"))}


# --- Claim ---
# The verbatim source-span + faithfulness columns travel in the bundle so the
# provenance + hallucination verdict are portable. chunk_id is serialized for completeness, but the
# importer does NOT restore it (chunks are a re-derived cache with fresh ids — see importer.py): it is
# BRAIN-SCOPED to NULL, while source_quote/quote_start/quote_end/source_verified restore verbatim (the
# offsets stay valid against the deterministically re-derived chunk text).
# The valid-time columns (valid_from/valid_to/valid_precision) are plain timestamps
# (no FK to scope), so they travel + restore VERBATIM — the brain's time-scoped facts survive transfer.
def claim_to_record(c: Claim) -> dict:
    return {"id": str(c.id), "node_id": str(c.node_id), "text": c.text,
            "source_id": str(c.source_id) if c.source_id else None, "status": c.status,
            "contradicts": str(c.contradicts) if c.contradicts else None,
            "created_at": _iso(c.created_at), "superseded_at": _iso(c.superseded_at),
            "superseded_by": str(c.superseded_by) if c.superseded_by else None,
            "chunk_id": str(c.chunk_id) if c.chunk_id else None,
            "source_quote": c.source_quote, "quote_start": c.quote_start,
            "quote_end": c.quote_end, "source_verified": c.source_verified,
            # Valid-time travels verbatim (datetimes → ISO). No FK to scope — these
            # are plain timestamps, so they restore exactly (unlike chunk_id).
            "valid_from": _iso(c.valid_from), "valid_to": _iso(c.valid_to),
            "valid_precision": c.valid_precision}


def record_to_claim_kwargs(rec: dict) -> dict:
    """Returns claim fields incl. the two self-FKs (contradicts + superseded_by) + the
    source-span columns. The importer inserts both self-FKs NULL first, then sets them in a second pass,
    so it also reads rec['contradicts'] / rec['superseded_by'] separately. chunk_id is DELIBERATELY not
    returned — the importer leaves it NULL (brain-scoped; chunks are re-derived with fresh ids), while
    the span provenance (source_quote/quote_start/quote_end/source_verified) restores verbatim. A
    legacy bundle omits these keys → .get() defaults keep the codec tolerant (source_verified → True,
    i.e. legacy claims import unflagged)."""
    return {"id": uuid.UUID(rec["id"]), "node_id": uuid.UUID(rec["node_id"]), "text": rec["text"],
            "source_id": _uid(rec.get("source_id")), "status": rec.get("status", "active"),
            "contradicts": _uid(rec.get("contradicts")),
            "created_at": _dt(rec.get("created_at")), "superseded_at": _dt(rec.get("superseded_at")),
            "superseded_by": _uid(rec.get("superseded_by")),
            "source_quote": rec.get("source_quote"), "quote_start": rec.get("quote_start"),
            "quote_end": rec.get("quote_end"),
            "source_verified": rec.get("source_verified", True),
            # Valid-time restores verbatim; a legacy bundle omits these keys → .get()
            # defaults keep the codec tolerant (the claim imports as undated).
            "valid_from": _dt(rec.get("valid_from")), "valid_to": _dt(rec.get("valid_to")),
            "valid_precision": rec.get("valid_precision")}


# --- Source ---
def source_to_record(s: Source) -> dict:
    return {"id": str(s.id), "title": s.title, "context_note": s.context_note or "",
            "description": s.description or "", "content_type": s.content_type or "",
            "denoise_enabled": s.denoise_enabled, "status": s.status,
            "ingested_at": _iso(s.ingested_at),
            "storage_key": uri_to_key(s.storage_uri),
            "converted_md_key": uri_to_key(s.converted_md_uri),
            "denoised_md_key": uri_to_key(s.denoised_md_uri)}


def record_to_source_kwargs(rec: dict, storage) -> dict:
    """Rebuild Source kwargs, repopulating *_uri from bare keys in the ACTIVE provider's scheme."""
    skey = rec["storage_key"]
    ckey = rec.get("converted_md_key")
    dkey = rec.get("denoised_md_key")
    return {"id": uuid.UUID(rec["id"]), "title": rec["title"],
            "context_note": rec.get("context_note", ""), "description": rec.get("description", ""),
            "content_type": rec.get("content_type", ""),
            "denoise_enabled": rec.get("denoise_enabled", True), "status": rec.get("status", "ingested"),
            "ingested_at": _dt(rec.get("ingested_at")),
            "storage_uri": key_for(storage, skey),
            "converted_md_uri": key_for(storage, ckey) if ckey else None,
            "denoised_md_uri": key_for(storage, dkey) if dkey else None}


# --- Page (non-derived only; entity pages are re-rendered, not serialized) ---
# updated_at is server-managed (reset on insert) — intentionally not serialized.
def page_to_record(p: Page) -> dict:
    return {"id": str(p.id), "path": p.path, "kind": p.kind, "body": p.body or ""}


# --- Chunk (only the non-deterministic blurb is persisted; text/embedding are re-derived) ---
def chunk_to_record(c: Chunk) -> dict:
    """Serialize the non-deterministic blurb + lookup keys. text and embedding are re-derived on
    import from the stored markdown and build_context_block/build_embed_text respectively."""
    return {"source_id": str(c.source_id), "ordinal": c.ordinal, "context": c.context or ""}


# --- Event ---
# actor_id (WHO curated) rides the bundle so knowledge-decision attribution travels with the brain.
# The import side (importer.py, events pass) treats it as UNTRUSTED: it is kept ONLY when it resolves
# to an EXISTING local identities row, and NULLed ("unattributed") otherwise — so an honest transfer's
# foreign-instance actor becomes unattributed rather than dangling, and a crafted id can't be written
# verbatim. The human-readable summary carries the reason regardless.
def event_to_record(e: Event) -> dict:
    # B₁: the tamper-evident seal fields (seq/prev_hash/entry_hash) ride the bundle so the recipient can
    # re-verify the transferred chain server-side. They are UNTRUSTED on import (see importer.py events
    # pass): the server recomputes and compares — a doctored event + forged hash is caught.
    return {"id": str(e.id), "ts": _iso(e.ts), "kind": e.kind, "summary": e.summary or "",
            "actor_id": str(e.actor_id) if e.actor_id else None,
            "seq": e.seq, "prev_hash": e.prev_hash, "entry_hash": e.entry_hash}


def record_to_event_kwargs(rec: dict) -> dict:
    # seq/prev_hash/entry_hash default to None (a pre-B₁ bundle omits them → the event imports as a
    # pre-seal legacy row, non-breaking). .get() keeps the codec tolerant of older/partial records.
    return {"id": uuid.UUID(rec["id"]), "ts": _dt(rec.get("ts")), "kind": rec["kind"],
            "summary": rec.get("summary", ""), "actor_id": _uid(rec.get("actor_id")),
            "seq": rec.get("seq"), "prev_hash": rec.get("prev_hash"),
            "entry_hash": rec.get("entry_hash")}


# --- The self-building vocabulary (entity_type / relation_type) ---------------------
# The vocab rows carry EVERY portable column: canonical_label, definition, status, the reversible
# `merged_into_id` alias/merge history, usage_count, learned aliases, and the optional schema.org /
# wikidata hints. Three fields are DELIBERATELY not serialized (mirroring node/edge/chunk):
#   * embedding — a rebuildable cache; re-derived from "label: definition" under the IMPORTING brain's
#     embedder (importer.py). Serializing a raw vector would be dead weight AND wrong across embedders:
#     a vector from model A is meaningless under model B, and would poison the pgvector band-match
#     against locally-embedded content. Re-deriving keeps the vocab in ONE embedding space (correct).
#   * tenant_id — the inert row-scope seam; stamped on import, NEVER trusted from the bundle.
#   * brain_id  — stamped on import to the brain being imported (a crafted brain_id must not stick).
# merged_into_id is a self-FK the DB does not brain-scope; the importer wires it in a second pass,
# linking ONLY when the target resolves within the brain being imported (else NULL) — see importer.py.
def entity_type_to_record(t: EntityType) -> dict:
    return {"id": str(t.id), "canonical_label": t.canonical_label,
            "definition": t.definition or "", "status": t.status,
            "merged_into_id": str(t.merged_into_id) if t.merged_into_id else None,
            "usage_count": t.usage_count or 0, "aliases": list(t.aliases or []),
            "schema_org_type": t.schema_org_type, "wikidata_qid": t.wikidata_qid,
            "created_at": _iso(t.created_at)}


def record_to_entity_type_kwargs(rec: dict) -> dict:
    """ALL entity_type fields EXCEPT the self-FK merged_into_id, which the importer inserts NULL first
    and wires (brain-scoped) in a second pass — so it reads rec['merged_into_id'] separately."""
    return {"id": uuid.UUID(rec["id"]), "canonical_label": rec["canonical_label"],
            "definition": rec.get("definition", ""), "status": rec.get("status", "proposed"),
            "merged_into_id": _uid(rec.get("merged_into_id")),
            "usage_count": rec.get("usage_count", 0), "aliases": list(rec.get("aliases") or []),
            "schema_org_type": rec.get("schema_org_type"), "wikidata_qid": rec.get("wikidata_qid"),
            "created_at": _dt(rec.get("created_at"))}


def relation_type_to_record(t: RelationType) -> dict:
    """Same shape as entity_type PLUS the domain/range endpoint-type id arrays (bare uuids referencing
    entity_type ids). Serialized as string arrays; the importer scopes them to the imported brain's
    entity types (dropping any cross-brain ref) — mirroring the merged_into_id/canonical FK scoping."""
    rec = entity_type_to_record(t)  # same base columns
    rec["domain_type_ids"] = [str(x) for x in t.domain_type_ids] if t.domain_type_ids else None
    rec["range_type_ids"] = [str(x) for x in t.range_type_ids] if t.range_type_ids else None
    return rec


def record_to_relation_type_kwargs(rec: dict) -> dict:
    kw = record_to_entity_type_kwargs(rec)
    dom = rec.get("domain_type_ids")
    rng = rec.get("range_type_ids")
    kw["domain_type_ids"] = [uuid.UUID(x) for x in dom] if dom else None
    kw["range_type_ids"] = [uuid.UUID(x) for x in rng] if rng else None
    return kw


# --- JSONL codec ---
def dump_jsonl(rows: list[dict]) -> bytes:
    return ("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)).encode("utf-8")


def load_jsonl(blob: bytes) -> list[dict]:
    return [json.loads(line) for line in blob.decode("utf-8").splitlines() if line.strip()]
