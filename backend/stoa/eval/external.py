"""Engine-gate datasets: an OPT-IN, download-on-demand seam mapping field-standard multi-hop
QA sets (MuSiQue / 2WikiMultiHopQA / MultiHop-RAG) into stoa's EvalSet shape. No dataset is committed
(licensing); the real data is downloaded by the user via docs/eval-setup.md and loaded from `data_dir`.
A tiny SYNTHETIC `*.sample.jsonl` per dataset (committed) unit-tests the mapping without downloading.

This is the seam only — no curation/tuning. Returns None (never raises) when data is absent so the
caller can print a download hint instead of crashing."""
from __future__ import annotations

import json
from pathlib import Path

from stoa.eval.fixtures import EvalQuery, EvalSet, GoldPassage

_KNOWN = {"musique", "2wiki", "multihop_rag"}


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _map_multihop_rag(rows: list[dict]) -> list[EvalQuery]:
    out = []
    for i, r in enumerate(rows):
        ev = r.get("evidence_list") or []
        is_null = (r.get("question_type") == "null_query") or not ev
        out.append(EvalQuery(
            id=f"multihop_rag-{i}", question=r["query"], content_type="external",
            multi_hop=len(ev) > 1,
            no_answer_expected=is_null,
            must_cite=not is_null,
            relevant_source_ids=[e["title"] for e in ev],
            gold_passages=[GoldPassage(source=e["title"], quote=e.get("fact", "")) for e in ev if e.get("fact")],
            expected_answer_points=[] if is_null else [r["answer"]],
        ))
    return out


def _map_musique(rows: list[dict]) -> list[EvalQuery]:
    out = []
    for i, r in enumerate(rows):
        supporting = [p for p in r.get("paragraphs", []) if p.get("is_supporting")]
        answerable = r.get("answerable", True)
        out.append(EvalQuery(
            id=f"musique-{r.get('id', i)}", question=r["question"], content_type="external",
            multi_hop=len(supporting) > 1,
            no_answer_expected=not answerable,
            must_cite=answerable,
            relevant_source_ids=[p["title"] for p in supporting],
            gold_passages=[GoldPassage(source=p["title"], quote=p.get("paragraph_text", "")[:120]) for p in supporting],
            expected_answer_points=[] if not answerable else [r.get("answer", "")],
        ))
    return out


def _map_2wiki(rows: list[dict]) -> list[EvalQuery]:
    out = []
    for r in rows:
        sf_titles = [t for t, _ in r.get("supporting_facts", [])]
        out.append(EvalQuery(
            id=f"2wiki-{r.get('_id', len(out))}", question=r["question"], content_type="external",
            multi_hop=len(set(sf_titles)) > 1,
            relevant_source_ids=sorted(set(sf_titles)),
            expected_answer_points=[r.get("answer", "")],
        ))
    return out


_MAPPERS = {"multihop_rag": _map_multihop_rag, "musique": _map_musique, "2wiki": _map_2wiki}


def load_external_dataset(name: str, *, data_dir: str, sample: bool = False) -> EvalSet | None:
    """Load a field-standard dataset into an EvalSet, or None if unknown / data absent (never raises).
    `sample=True` loads the tiny committed synthetic `<name>.sample.jsonl` (for tests/wiring); else the
    real `<name>.jsonl` the user downloaded into `data_dir`."""
    if name not in _KNOWN:
        return None
    fname = f"{name}.sample.jsonl" if sample else f"{name}.jsonl"
    path = Path(data_dir) / fname
    if not path.exists():
        return None
    try:
        rows = _read_jsonl(path)
        return EvalSet(corpus_snapshot=f"external:{name}", seed_k=5, queries=_MAPPERS[name](rows))
    except Exception:  # malformed file → treat as absent (caller prints a hint), never crash a run
        return None
