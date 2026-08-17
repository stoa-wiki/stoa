"""The validity decision as a pure function: classify whether an A/B's arms can
share one ingested brain (single-ingest — valid + de-confounded for retrieval-time changes) or
must each rebuild (double-ingest — required when an ingestion-touching field differs).

The field tags are the single chokepoint that future-proofs the freeze-and-reuse plan: when
chunk overlap/sizing and contextual retrieval add settings, register them in
_INGESTION_TOUCHING and auto-detect flips those A/Bs to double with no caller change."""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Literal

# Field name → is it ingestion-touching? (changes the stored corpus/graph representation).
# Retrieval-time fields (graph_depth, hybrid, reranker) are invariant for a built brain.
_INGESTION_TOUCHING = {"embed_model", "chunk_target_tokens", "chunk_overlap_tokens",
                       "contextual_enabled", "content_aware_extraction", "extraction_span",
                       "extraction_valid_time", "reconcile_contradiction_prefilter",
                       "extraction_type_prior"}


@dataclass
class ArmConfig:
    graph_depth: int | None = None      # retrieval-time
    hybrid: bool | None = None          # retrieval-time
    reranker: str = ""                  # retrieval-time (per-brain model id; "" = off)
    ppr_enabled: bool | None = None     # retrieval-time (PPR is invariant for a built brain)
    gate_enabled: bool | None = None    # retrieval-time (the gate is invariant for a built brain)
    embed_model: str | None = None      # INGESTION-touching (changes stored vectors → rebuild)
    chunk_target_tokens: int | None = None   # INGESTION-touching (re-chunk → re-embed)
    chunk_overlap_tokens: int | None = None  # INGESTION-touching
    contextual_enabled: bool | None = None   # INGESTION-touching (per-chunk LLM blurb)
    content_aware_extraction: bool | None = None  # INGESTION-touching (genre-aware extraction)
    extraction_span: bool | None = None  # INGESTION-touching (verbatim source-span per claim)
    extraction_valid_time: bool | None = None  # INGESTION-touching (valid-time per claim)
    # Functional exit-gate RUN_EVAL hooks (classification layer):
    seed_vector: bool | None = None      # RETRIEVAL-time (G1 vector node-seeding: how a built brain is
                                         # queried, invariant for the stored corpus → single-ingest McNemar)
    reconcile_contradiction_prefilter: bool | None = None  # INGESTION-touching (G2: flipping it changes
                                         # which contradictions are flagged → supersession → stored graph)
    extraction_type_prior: bool | None = None  # INGESTION-touching (the soft-prior shortlist
                                         # injected into EXTRACT → changes the extracted types → stored graph;
                                         # the "no recall harm" A/B flips it on corpus_multihop)


# Fail LOUDLY at import if a name in _INGESTION_TOUCHING isn't a real ArmConfig field — a typo or a
# not-yet-added field must never be silently ignored (that would misclassify an ingestion-touching
# A/B as 'single' and run a confounded, invalid eval). The set is designed to grow, so
# this guard protects the module's core validity guarantee exactly when it's most likely to break.
_FIELD_NAMES = {f.name for f in fields(ArmConfig)}
assert _INGESTION_TOUCHING <= _FIELD_NAMES, (
    f"unknown ArmConfig fields in _INGESTION_TOUCHING: {_INGESTION_TOUCHING - _FIELD_NAMES}")


def classify_ingest_mode(arms: list[ArmConfig]) -> tuple[Literal["single", "double"], str]:
    """('single', reason) when arms differ ONLY in retrieval-time fields; ('double', reason) when
    any ingestion-touching field differs between arms. A single arm (or identical arms) → single."""
    for name in sorted(_INGESTION_TOUCHING):
        values = {getattr(a, name) for a in arms}
        if len(values) > 1:
            return "double", f"ingestion-touching field {name!r} differs between arms → rebuild per arm"
    return "single", "arms differ only in retrieval-time settings → one shared ingest"
