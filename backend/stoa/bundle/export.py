"""Write-through export: refresh a brain's on-disk bundle from current DB state.

Graph JSONL files are always FULL-REWRITTEN (small, idempotent, correct). Entity wiki pages are
incremental on the hot path (pages="touched") and full on backfill (pages="all"). Callers wrap
this best-effort — a storage failure must never fail the ingest (see runner.py)."""
from __future__ import annotations

import io
import json
import uuid
import zipfile
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.bundle import layout, rdf, serialize
from stoa.bundle.okf import render_index, render_log, render_okf_page
from stoa.ingest.pages import render_entity_page_from_db, slugify
from stoa.models import Brain, Chunk, Claim, Edge, Event, Node, Page, Source
from stoa.vocab_models import EntityType, RelationType


@dataclass
class ExportSummary:
    nodes: int = 0
    edges: int = 0
    claims: int = 0
    sources: int = 0
    pages: int = 0
    events: int = 0
    entity_types: int = 0
    relation_types: int = 0
    entity_pages_written: int = 0


def _brain_manifest_fields(brain) -> dict:
    return {"id": str(brain.id), "name": brain.name, "description": brain.description or "",
            "conventions": brain.conventions or "", "auto_write": bool(brain.auto_write),
            "curation_shared": bool(brain.curation_shared),
            "created_at": brain.created_at.isoformat() if brain.created_at else None}


def _source_titles_for(session: Session, node_id: uuid.UUID,
                       titles_by_id: dict[uuid.UUID, str]) -> list[str]:
    """Distinct source titles contributing this node's claims + outgoing edges (for OKF
    frontmatter), resolved from a precomputed {source_id: title} map."""
    sids: set[uuid.UUID] = set()
    for c in session.execute(select(Claim.source_id).where(Claim.node_id == node_id)).scalars():
        if c:
            sids.add(c)
    for e in session.execute(select(Edge.source_id).where(Edge.src_node_id == node_id)).scalars():
        if e:
            sids.add(e)
    return sorted(titles_by_id.get(sid, "") for sid in sids if titles_by_id.get(sid))


def _write_entity_page(session: Session, storage, brain_id: uuid.UUID, node: Node,
                       titles_by_id: dict[uuid.UUID, str]) -> None:
    body = render_entity_page_from_db(session, node)
    out = render_okf_page(node_type=node.type, node_id=str(node.id), title=node.name,
                          source_titles=_source_titles_for(session, node.id, titles_by_id),
                          created=None, updated=None, body=body)
    storage.put(layout.wiki_entity_key(brain_id, slugify(node.name)), out.encode("utf-8"))


def write_through(session: Session, storage, brain_id: uuid.UUID, *, embedding_model_id: str,
                  pages: Literal["all", "touched"] = "touched",
                  touched_node_ids: list[str] | None = None,
                  deleted_slugs=()) -> ExportSummary:
    """Refresh the on-disk bundle for brain_id. pages="all" re-renders every entity page;
    pages="touched" re-renders only touched_node_ids. Graph files are always full-rewritten."""
    brain = session.get(Brain, brain_id)
    if brain is None:
        raise ValueError(f"brain {brain_id} not found")

    nodes = list(session.execute(select(Node).where(Node.brain_id == brain_id)).scalars())
    edges = list(session.execute(select(Edge).where(Edge.brain_id == brain_id)).scalars())
    claims = list(session.execute(select(Claim).where(Claim.brain_id == brain_id)).scalars())
    sources = list(session.execute(select(Source).where(Source.brain_id == brain_id)).scalars())
    titles_by_id = {s.id: s.title for s in sources}
    all_pages = list(session.execute(select(Page).where(Page.brain_id == brain_id)
                                     .order_by(Page.path)).scalars())
    # B₁: emit events in CHAIN order (seq ASC) so the tamper-evident hash-chain travels + re-verifies
    # cleanly. Pre-seal legacy rows (seq NULL) sort FIRST (nulls_first) — they predate the seal; ts/id
    # are the stable tiebreak among them. The wiki log below renders newest-first from the reverse.
    events = list(session.execute(
        select(Event).where(Event.brain_id == brain_id)
        .order_by(Event.seq.asc().nulls_first(), Event.ts.asc(), Event.id.asc())
    ).scalars())
    nonderived = [p for p in all_pages if p.kind not in layout.DERIVED_PAGE_KINDS]

    # --- graph/*.jsonl (full rewrite) ---
    storage.put(layout.graph_key(brain_id, "sources"),
                serialize.dump_jsonl([serialize.source_to_record(s) for s in sources]))
    storage.put(layout.graph_key(brain_id, "nodes"),
                serialize.dump_jsonl([serialize.node_to_record(n) for n in nodes]))
    storage.put(layout.graph_key(brain_id, "edges"),
                serialize.dump_jsonl([serialize.edge_to_record(e) for e in edges]))
    storage.put(layout.graph_key(brain_id, "claims"),
                serialize.dump_jsonl([serialize.claim_to_record(c) for c in claims]))
    storage.put(layout.graph_key(brain_id, "pages"),
                serialize.dump_jsonl([serialize.page_to_record(p) for p in nonderived]))
    storage.put(layout.graph_key(brain_id, "events"),
                serialize.dump_jsonl([serialize.event_to_record(e) for e in events]))

    # --- entity_type / relation_type (F4): the self-building vocabulary rides the bundle ---
    # ALL vocab rows travel, INCLUDING merged (aliased) losers — the reversible `merged_into_id` alias
    # history is part of the consolidated result. The type_merge LEDGER + type_merge_suggestion QUEUE are
    # instance-local operational state and are DELIBERATELY not carried (the consolidated result travels
    # via merged_into_id + the node/edge canonical FKs; un-doing the sender's past merges isn't a
    # portability requirement). Embeddings are NOT serialized — re-derived from label+definition under the
    # importing brain's embedder (serialize.py), keeping the vocab in ONE embedding space.
    entity_types = list(session.execute(
        select(EntityType).where(EntityType.brain_id == brain_id).order_by(EntityType.created_at)
    ).scalars())
    relation_types = list(session.execute(
        select(RelationType).where(RelationType.brain_id == brain_id).order_by(RelationType.created_at)
    ).scalars())
    storage.put(layout.graph_key(brain_id, "entity_types"),
                serialize.dump_jsonl([serialize.entity_type_to_record(t) for t in entity_types]))
    storage.put(layout.graph_key(brain_id, "relation_types"),
                serialize.dump_jsonl([serialize.relation_type_to_record(t) for t in relation_types]))

    # --- graph/graph.jsonld (the W3C JSON-LD standards export) ---
    # A read-only MAPPING over the same graph — nodes/edges/claims typed by the consolidated canonical
    # vocabulary (schema.org where mapped, stoa namespace otherwise), claims carrying provenance +
    # supersession. Full-rewritten every time (like the JSONL), so the standards view never drifts from
    # the graph. Derived/export-only: never read back on import (graph/*.jsonl stays the source of truth).
    storage.put(layout.graph_jsonld_key(brain_id),
                json.dumps(rdf.graph_to_jsonld(session, brain_id),
                           ensure_ascii=False, indent=2).encode("utf-8"))

    # --- chunks.jsonl (only the non-deterministic blurbs; text/embedding re-derived on import) ---
    chunks = list(session.execute(
        select(Chunk).where(Chunk.brain_id == brain_id).order_by(Chunk.source_id, Chunk.ordinal)
    ).scalars())
    storage.put(layout.graph_key(brain_id, "chunks"),
                serialize.dump_jsonl([serialize.chunk_to_record(c) for c in chunks]))

    # --- brain.json manifest ---
    manifest = {
        "schema_version": layout.SCHEMA_VERSION,
        "brain": _brain_manifest_fields(brain),
        "embedding": {"model_id": brain.embed_model_id or embedding_model_id,
                      "dim": brain.embed_dim},
        "counts": {"sources": len(sources), "nodes": len(nodes), "edges": len(edges),
                   "claims": len(claims), "pages": len(all_pages), "events": len(events),
                   "entity_types": len(entity_types), "relation_types": len(relation_types)},
    }
    storage.put(layout.brain_json_key(brain_id),
                json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))

    # --- wiki/ projection ---
    storage.put(layout.wiki_index_key(brain_id),
                render_index([(p.path, p.kind) for p in all_pages]).encode("utf-8"))
    storage.put(layout.wiki_log_key(brain_id),
                render_log([(e.ts.date().isoformat() if e.ts else "unknown", e.kind, e.summary)
                            for e in reversed(events)]).encode("utf-8"))

    entity_written = 0
    if pages == "all":
        for n in nodes:
            _write_entity_page(session, storage, brain_id, n, titles_by_id)
            entity_written += 1
    else:
        wanted = {uuid.UUID(t) for t in (touched_node_ids or [])}
        for n in nodes:
            if n.id in wanted:
                _write_entity_page(session, storage, brain_id, n, titles_by_id)
                entity_written += 1

    for p in nonderived:
        # answers/<slug>.md etc — write the body verbatim under wiki/<path>
        storage.put(layout.wiki_page_key(brain_id, p.path), (p.body or "").encode("utf-8"))

    for slug in deleted_slugs:
        storage.delete(layout.wiki_entity_key(brain_id, slug))

    return ExportSummary(nodes=len(nodes), edges=len(edges), claims=len(claims),
                         sources=len(sources), pages=len(all_pages), events=len(events),
                         entity_types=len(entity_types), relation_types=len(relation_types),
                         entity_pages_written=entity_written)


def export_full(session: Session, storage, brain_id: uuid.UUID, *,
                embedding_model_id: str) -> ExportSummary:
    """Full export (backfill for a pre-existing brain / reconcile after a lost write-through)."""
    return write_through(session, storage, brain_id, embedding_model_id=embedding_model_id,
                         pages="all")


def export_zip_bytes(session: Session, storage, brain_id: uuid.UUID, *,
                     embedding_model_id: str) -> bytes:
    """Assemble a brain's FULL portable bundle as an in-memory zip and return its bytes.

    Two steps:
      1. `export_full(...)` refreshes the DERIVED bundle files to current DB state (graph JSONL +
         wiki projection + brain.json) — the SAME server-disk write the default `bundle` export does,
         so the two never diverge.
      2. Read back EVERY key under the brain's bundle prefix and zip it. The raw ORIGINALS + the
         processed markdown are written by the INGEST pipeline (not by export_full/write_through), so
         reading the whole `brains/{brain_id}/` prefix is the only faithful way to capture them — a
         helper factored purely out of write_through would silently omit the user's actual files.

    Entry paths are RELATIVE to the bundle root (the `brains/{brain_id}/` prefix is stripped), so the
    archive is a clean, portable, brain-id-agnostic bundle. HYGIENE (access-shaped): everything under
    the prefix is this brain's OWN content — instance settings/credentials never live under a brain
    prefix, and a sibling brain's fixed-length-UUID keys can't match — so the archive can never carry
    secrets or another brain's data. Entries are additionally verified relative + traversal-free.

    The whole archive is buffered in memory (BytesIO). Acceptable for the single-tenant self-host
    bundle sizes this serves; a future very-large-brain path could stream (zipstream) instead."""
    export_full(session, storage, brain_id, embedding_model_id=embedding_model_id)
    prefix = layout.bundle_prefix(brain_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for key in storage.iter_keys(prefix):
            if not key.startswith(prefix):
                continue  # defensive: an implementation that ignored the prefix can't leak siblings
            entry = key[len(prefix):]
            # Path-safety gate: only clean, RELATIVE, POSIX entries land in the archive. Reject absolute
            # paths and `..` traversal in EITHER separator form, and ANY backslash. This is a real gate,
            # not just belt-and-suspenders: ingest embeds an attacker-controllable upload filename verbatim
            # in the raw key (a lower-trust WRITE-grantee can plant it), and a POSIX FS treats `\` as an
            # ordinary char — so a key like `raw/<sid>/..\..\evil.txt` reaches here and, unstripped, is a
            # Windows/naive-extractor zip-slip that detonates on the OWNER's extraction. Bundle keys never
            # legitimately contain `\` or `..`, so dropping such an entry is safe. (Root fix — sanitizing
            # filenames at ingest + validating keys on storage write — is a tracked follow-up.)
            norm = entry.replace("\\", "/")
            if not entry or "\\" in entry or norm.startswith("/") or ".." in norm.split("/"):
                continue
            try:
                data = storage.get(key)
            except KeyError:
                continue  # a key vanished between listing and read — skip it rather than fail
            zf.writestr(entry, data)
    return buf.getvalue()
