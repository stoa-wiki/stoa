"""The eval-brain staleness guard: a fingerprint over everything an INGESTION-touching change
would alter — corpus bytes, the ingest-time model identity, and all of stoa/ingest/**.py.

Deliberately does NOT hash retrieval code or retrieval-time settings: those are what an A/B
*varies*, and they don't invalidate an already-built graph (the validity rule). A
persisted brain whose fingerprint matches is safe to reuse for a retrieval-time change; any
mismatch means the corpus or the ingestion logic moved → rebuild."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

# Single source of truth: hash exactly the files corpus.py ingests (importing avoids drift —
# add an extension there and the fingerprint covers it automatically). corpus.py does not import
# this module, so there's no circular import. Guarded by tests/test_eval_fingerprint.py.
from stoa.eval.corpus import _SUPPORTED, _is_corpus_file


@dataclass
class Fingerprint:
    digest: str            # sha256 hex of the whole composite
    components: dict       # the parts, for a human-readable manifest entry


def _hash_corpus(corpus_dir: str) -> str:
    """Hash each supported file's name + bytes, sorted by name (order-independent, content-exact)."""
    h = hashlib.sha256()
    for path in sorted(Path(corpus_dir).iterdir(), key=lambda p: p.name):
        if not _is_corpus_file(path):
            continue
        h.update(path.name.encode())
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def _hash_ingest_code() -> str:
    """Hash every .py under stoa/ingest/ (sorted by relative path; path + bytes). Any chunking /
    extraction / resolve change re-hashes → forces a rebuild. The whole package, not a curated
    subset, is the maximally-safe choice."""
    ingest_dir = Path(__file__).resolve().parent.parent / "ingest"
    h = hashlib.sha256()
    for path in sorted(ingest_dir.rglob("*.py"), key=lambda p: str(p.relative_to(ingest_dir))):
        h.update(str(path.relative_to(ingest_dir)).encode())
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def compute_ingest_fingerprint(corpus_dir: str, *, llm_provider: str,
                               describe_model_id: str, extract_model_id: str,
                               reconcile_model_id: str, embed_model_id: str,
                               chunk_target_tokens: int = 512,
                               chunk_overlap_tokens: int = 64,
                               contextual_enabled: bool = True,
                               content_aware_extraction: bool = True,
                               extraction_span: bool = True,
                               extraction_valid_time: bool = True,
                               extraction_type_prior: bool = True) -> Fingerprint:
    """Fingerprint over everything an ingestion-touching change alters. The inference identity is
    the THREE tiers ingestion actually invokes — DESCRIBE/EXTRACT/RECONCILE (pipeline.py) — not the
    chat tier (which never touches the graph). stoa allows per-task models (STOA_MODEL_EXTRACT etc.),
    so a tier swap must move the digest, else --reuse-brain would silently score a stale graph.

    Chunk sizing (chunk_target_tokens/chunk_overlap_tokens) is part of the ingest identity too:
    changing the target size or overlap re-splits documents → different stored chunks AND embeddings,
    so a reused brain built at one chunk size must be invalidated when it changes. The defaults
    (512/64) match the Settings defaults, so the existing CLI caller keeps reusing correctly until
    it passes each A/B arm's actual chunk params explicitly. contextual_enabled and
    content_aware_extraction also default True to match the runtime Settings defaults
    (contextual_retrieval / content_aware_extraction) — a brain built with genre-aware extraction
    on has a different graph than one built with it off, so the value is part of the ingest identity.
    _hash_ingest_code() catches a code edit; this catches an env/flag-driven param change with the
    code unchanged."""
    corpus = _hash_corpus(corpus_dir)
    ingest_code = _hash_ingest_code()
    components = {
        "corpus": corpus,
        "ingest_code": ingest_code,
        "llm_provider": llm_provider,
        "describe_model_id": describe_model_id,
        "extract_model_id": extract_model_id,
        "reconcile_model_id": reconcile_model_id,
        "embed_model_id": embed_model_id,
        "chunk_target_tokens": chunk_target_tokens,
        "chunk_overlap_tokens": chunk_overlap_tokens,
        "contextual_enabled": contextual_enabled,
        "content_aware_extraction": content_aware_extraction,
        # The two extraction-shaping flags. Each alters the STORED claim representation
        # (source-span provenance; valid-time), so a reused frozen brain built at one flag value
        # must be invalidated when an A/B flips it (else --reuse-brain scores a stale graph — the
        # exit-gate prereq). The span flag is registered only in _INGESTION_TOUCHING; valid-time keys BOTH here.
        "extraction_span": extraction_span,
        "extraction_valid_time": extraction_valid_time,
        # The soft-prior gate: flipping extraction_type_prior changes the shortlist injected into
        # EXTRACT → a different extracted type graph, so a reused frozen brain built at one value must be
        # invalidated when an A/B flips it (the soft-prior no-harm ablation's prereq).
        "extraction_type_prior": extraction_type_prior,
    }
    composite = hashlib.sha256(
        json.dumps(components, sort_keys=True).encode()
    ).hexdigest()
    return Fingerprint(digest=composite, components=components)


def diff_components(current: dict, prior: dict) -> list[str]:
    """Names of the fingerprint components that differ (current vs a manifest-stored prior).
    Used to tell the operator WHY a reused brain was rejected (no silent rebuild)."""
    keys = set(current) | set(prior)
    return sorted(k for k in keys if current.get(k) != prior.get(k))
