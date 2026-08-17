"""The eval-set fixture schema + loader. The eval set is DATA, not code (corpus-agnostic):
positive query→source labels plus optional axes (named_thing / graph_dependent /
no_answer_expected). Labels name SOURCES (stable across re-chunking), never chunk ids."""
from __future__ import annotations

from typing import Literal

import yaml
from pydantic import BaseModel, Field


class GoldPassage(BaseModel):
    """A passage-level gold label. Rebuild-stable: anchored to a verbatim `quote` (matched as
    a substring of a retrieved chunk's text), NOT a chunk UUID (which changes every ingest). `section`
    is an optional secondary breadcrumb cross-check. `source` is the corpus filename (the stable
    Source title), so a passage always names which document it lives in."""
    source: str                 # corpus filename (stable Source title)
    quote: str                  # verbatim snippet from that source — the primary, rebuild-stable anchor
    section: str = ""           # optional section-breadcrumb anchor (advisory)


class GoldBridge(BaseModel):
    """The synonym-bridge gold for a G1 (vector node-seeding) query: an entity introduced by its
    canonical NAME in the establishing doc but referred to ONLY by a paraphrase in the synonym doc.
    `canonical_name` is the exact `Node.name` the vector-seed step must reach — the node_seed_recall
    gold. The other fields describe the construct the corpus-integrity guard checks. These blocks
    already exist in queries_synonyms.yaml; this submodel simply stops the loader from dropping them."""
    canonical_name: str
    synonym_phrase: str = ""
    establishing_doc: str = ""
    synonym_doc: str = ""


class EvalQuery(BaseModel):
    id: str
    question: str
    content_type: str                                   # transcript|email|summary|narrative|spec|…
    relevant_source_ids: list[str] = Field(default_factory=list)   # gold SOURCE ids/titles
    expected_answer_points: list[str] = Field(default_factory=list)
    # Single canonical gold answer + accepted surface variants, for SQuAD/HotpotQA-style EM & token-F1
    # (public multi-hop datasets: MuSiQue/2Wiki/HotpotQA). Optional + default-empty: the synthetic bench
    # keeps using `expected_answer_points`; a scorer prefers `answer`/`answer_aliases` when present.
    answer: str = ""
    answer_aliases: list[str] = Field(default_factory=list)
    must_cite: bool = True
    # optional axes (omit when N/A)
    named_thing: Literal["title-substring", "alias", "generic-to-named"] | None = None
    graph_dependent: bool = False                       # answer not findable from query keywords alone
    no_answer_expected: bool = False                    # brain should decline, not confabulate
    temporal: bool = False                              # schema tag only (no temporal machinery this phase)
    # passage-level gold (optional; source-level relevant_source_ids still works for single-hop).
    gold_passages: list[GoldPassage] = Field(default_factory=list)
    multi_hop: bool = False     # scored with All-Recall@k (every gold must be retrieved, not just one)
    # synonym-bridge gold (G1): the canonical entity a query must seed by SEMANTIC (not substring)
    # match. Optional — present only on the synonym eval set; drives the node_seed_recall metric.
    bridge: GoldBridge | None = None


class EvalSet(BaseModel):
    corpus_snapshot: str = ""
    seed_k: int = 8
    queries: list[EvalQuery] = Field(default_factory=list)


def load_eval_set(path: str) -> EvalSet:
    """Load + validate a queries.yaml. Raises ValueError on duplicate query ids."""
    with open(path) as fh:
        raw = yaml.safe_load(fh) or {}
    es = EvalSet.model_validate(raw)
    ids = [q.id for q in es.queries]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate query ids in eval set: {sorted(dupes)}")
    return es
