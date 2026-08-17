"""Public multi-hop-QA datasets → our open-retrieval bench format (additive; ZERO engine edits).

Downloads (cached), parses, and converts three public multi-hop QA datasets — MuSiQue-Ans, 2WikiMultiHopQA,
and HotpotQA (distractor) — into the shape ``stoa.eval.bench.batch_run`` already runs: a *pooled*
open-retrieval corpus directory of plain ``.md`` docs + a ``queries.yaml`` (the ``corpus_gen`` payload shape)
+ a JSON manifest. The shipped engine is reused only as a client; nothing here imports ``stoa.retrieval`` /
``stoa.ingest``.

Why "pooled + open-retrieval": each source ships per-question candidate paragraphs (gold + distractors). We
take the UNION of every sampled question's candidates as one shared corpus (dedup by (title, normalized
text)), so retrieval must discriminate the right gold docs out of the whole pool — the honest, un-gamed task
(not a per-question 10-paragraph multiple-choice). Every question is genuinely multi-hop, so its query id is
prefixed ``mh-`` → the bench report buckets it under ``multi_hop``.

Determinism: given ``(name, n, seed)`` the sampled question ids, the corpus slugs, and the manifest are
identical run-to-run (seeded ``random.Random``; stratified proportionally by hop-count (MuSiQue) or ``type``
(2Wiki/HotpotQA); stable orderings). Unit tests never hit the network — they pre-seed ``cache_dir`` with tiny
committed raw fixtures. One ``RUN_NET=1`` test proves the real download path.

Verified sources (HTTP 200):
  * MuSiQue-Ans dev    https://huggingface.co/datasets/dgslibisey/MuSiQue/resolve/main/musique_ans_v1.0_dev.jsonl
  * 2WikiMultiHopQA dev https://huggingface.co/datasets/voidful/2WikiMultihopQA/resolve/main/dev.json
  * HotpotQA dev distr. https://huggingface.co/datasets/hotpotqa/hotpot_qa/resolve/main/distractor/validation-00000-of-00001.parquet
    (parquet — converted ONCE at prep time to jsonl via ``uv run --with pyarrow``; pyarrow is NOT a stoa dep)"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import subprocess
import urllib.request
from dataclasses import asdict, dataclass, field

import yaml

from stoa.eval.fixtures import EvalQuery, EvalSet, GoldPassage
from stoa.eval.metrics import _normalize

DATASETS = ("musique", "2wiki", "hotpotqa")

# name → download/cache descriptor. ``cache_name`` is the parsed-ready file prepare_dataset looks for in
# cache_dir; a test pre-seeds exactly this name so no download happens. HotpotQA caches the CONVERTED jsonl.
_SOURCES: dict[str, dict] = {
    "musique": {
        "url": "https://huggingface.co/datasets/dgslibisey/MuSiQue/resolve/main/musique_ans_v1.0_dev.jsonl",
        "cache_name": "musique_ans_v1.0_dev.jsonl",
    },
    "2wiki": {
        "url": "https://huggingface.co/datasets/voidful/2WikiMultihopQA/resolve/main/dev.json",
        "cache_name": "2wiki_dev.json",
    },
    "hotpotqa": {
        "url": "https://huggingface.co/datasets/hotpotqa/hotpot_qa/resolve/main/distractor/validation-00000-of-00001.parquet",
        "cache_name": "hotpotqa_dev_distractor.jsonl",
        "parquet_name": "hotpotqa_dev_distractor.parquet",
    },
}


# ---------------------------------------------------------------------------------------------------
# Public manifest
# ---------------------------------------------------------------------------------------------------
@dataclass
class Manifest:
    """Provenance for one prepared dataset slice — what was sampled and how big the resulting corpus is.

    ``sampled_ids`` are the ORIGINAL (unprefixed) source question ids (the query ids in queries.yaml are
    additionally prefixed ``mh-<name>-``). ``n_gold_paras`` is the total count of gold-paragraph labels
    across the sampled questions (sum over questions of #gold paragraphs). ``strata`` maps the
    stratification key (hop-count for MuSiQue, ``type`` for 2Wiki/HotpotQA) → #sampled questions with it.
    """

    dataset: str
    seed: int
    n_questions: int
    sampled_ids: list[str]
    n_corpus_docs: int
    n_gold_paras: int
    strata: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------------------------------
# Internal record shape (uniform across all three sources)
# ---------------------------------------------------------------------------------------------------
@dataclass
class _Para:
    """One candidate paragraph. ``is_gold`` marks a supporting paragraph; ``gold_quote`` is a verbatim
    supporting sentence (or the paragraph's first sentence for MuSiQue), guaranteed to be a substring of
    the doc body we emit for this paragraph."""

    title: str
    text: str
    is_gold: bool
    gold_quote: str = ""


@dataclass
class _Record:
    id: str
    question: str
    answer: str
    answer_aliases: list[str]
    stratum: str
    paragraphs: list[_Para]


# ---------------------------------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------------------------------
def _first_sentence(text: str) -> str:
    """First sentence of ``text`` (up to & incl. the first .!? followed by space/end), else all of it.
    Always a verbatim prefix of ``text`` → a safe gold quote for MuSiQue's blob paragraphs."""
    text = (text or "").strip()
    m = re.search(r"[.!?](?=\s|$)", text)
    return text[: m.end()].strip() if m else text


def _join_sentences(sentences: list[str]) -> str:
    """Join a sentence list into one paragraph body (single spaces, each sentence stripped). Since the gold
    quote is one of these stripped sentences and metrics normalize whitespace, the quote stays a substring."""
    return " ".join(s.strip() for s in sentences if s is not None)


def _doc(title: str, body: str) -> str:
    """A plain-Markdown doc: H1 title, blank line, paragraph body. No YAML frontmatter (the eval corpus
    loader keys the Source on the filename)."""
    return f"# {title}\n\n{body}\n"


def _slug_title(title: str) -> str:
    """Filesystem-safe lowercase-hyphen slug of a title (letters/digits kept, runs collapsed, trimmed).
    Never empty and never leads with '_'/'.', so the emitted filename is always an ingestable corpus doc."""
    s = _normalize(title)  # casefold + collapse whitespace
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return (s or "doc")[:60]


def _para_slug(title: str, text: str) -> str:
    """Stable corpus filename for a paragraph: ``<title-slug>-<hash8>.md``.

    Pure function of ``(title, normalized text)`` — so (a) the SAME paragraph always maps to the SAME file
    (dedup by (title, normalized-text)), and (b) the slug we write for a gold paragraph EQUALS the slug we
    place in ``relevant_source_ids`` (gold-slug integrity for recall scoring). The hash covers the
    normalized text so whitespace-only differences collapse to one doc."""
    key = f"{title}\n{_normalize(text)}"
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
    return f"{_slug_title(title)}-{digest}.md"


# ---------------------------------------------------------------------------------------------------
# Cache / download (only the live path touches the network; tests pre-seed the cache)
# ---------------------------------------------------------------------------------------------------
def _download(url: str, dest: str) -> None:
    """Stream ``url`` to ``dest`` (atomic-ish via a .part temp). Only invoked on the live path."""
    tmp = dest + ".part"
    with urllib.request.urlopen(url) as resp, open(tmp, "wb") as fh:  # noqa: S310 (trusted HF URLs)
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            fh.write(chunk)
    os.replace(tmp, dest)


def _parquet_to_jsonl(parquet_path: str, out_jsonl: str) -> None:
    """Convert a parquet file to records-jsonl ONCE, via ``uv run --with pyarrow`` (pyarrow is not a stoa
    dependency). Only invoked on the live path (HotpotQA)."""
    code = (
        "import pandas as pd, sys; "
        "pd.read_parquet(sys.argv[1]).to_json(sys.argv[2], orient='records', lines=True)"
    )
    subprocess.run(
        ["uv", "run", "--with", "pyarrow", "python", "-c", code, parquet_path, out_jsonl],
        check=True,
    )


def _ensure_cached(name: str, cache_dir: str) -> str:
    """Return the path to the parsed-ready raw file for ``name`` in ``cache_dir``, downloading (and, for
    HotpotQA, converting the parquet) only if it is absent. Re-download never happens if the file exists."""
    src = _SOURCES[name]
    os.makedirs(cache_dir, exist_ok=True)
    cache_path = os.path.join(cache_dir, src["cache_name"])
    if os.path.exists(cache_path):
        return cache_path
    if name == "hotpotqa":
        parquet_path = os.path.join(cache_dir, src["parquet_name"])
        if not os.path.exists(parquet_path):
            _download(src["url"], parquet_path)
        _parquet_to_jsonl(parquet_path, cache_path)
    else:
        _download(src["url"], cache_path)
    return cache_path


def _read_jsonl(path: str) -> list[dict]:
    rows: list[dict] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


# ---------------------------------------------------------------------------------------------------
# Parsers — each returns a list[_Record]
# ---------------------------------------------------------------------------------------------------
def _parse_musique(path: str) -> list[_Record]:
    records: list[_Record] = []
    for d in _read_jsonl(path):
        hops = len(d.get("question_decomposition") or [])
        paras: list[_Para] = []
        for p in d["paragraphs"]:
            text = p["paragraph_text"]
            is_gold = bool(p.get("is_supporting"))
            paras.append(_Para(p["title"], text, is_gold,
                               _first_sentence(text) if is_gold else ""))
        records.append(_Record(
            id=str(d["id"]),
            question=d["question"],
            answer=d.get("answer", ""),
            answer_aliases=list(d.get("answer_aliases") or []),
            stratum=f"{hops}hop",
            paragraphs=paras,
        ))
    return records


def _parse_2wiki(path: str) -> list[_Record]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    records: list[_Record] = []
    for d in data:
        support_by_title: dict[str, list[int]] = {}
        for title, sid in d.get("supporting_facts", []):
            support_by_title.setdefault(title, []).append(int(sid))
        gold_titles = set(support_by_title)
        paras: list[_Para] = []
        for title, sentences in d["context"]:
            body = _join_sentences(sentences)
            is_gold = title in gold_titles
            quote = ""
            if is_gold and sentences:
                sid = next((i for i in support_by_title[title] if 0 <= i < len(sentences)), 0)
                quote = str(sentences[sid]).strip()
            paras.append(_Para(title, body, is_gold, quote))
        records.append(_Record(
            id=str(d["_id"]),
            question=d["question"],
            answer=d.get("answer", ""),
            answer_aliases=[],
            stratum=str(d.get("type", "") or "unknown"),
            paragraphs=paras,
        ))
    return records


def _parse_hotpotqa(path: str) -> list[_Record]:
    records: list[_Record] = []
    for d in _read_jsonl(path):
        sf = d.get("supporting_facts") or {}
        sf_titles = list(sf.get("title") or [])
        sf_sids = list(sf.get("sent_id") or [])
        support_by_title: dict[str, list[int]] = {}
        for title, sid in zip(sf_titles, sf_sids):
            support_by_title.setdefault(title, []).append(int(sid))
        gold_titles = set(support_by_title)
        ctx = d.get("context") or {}
        titles = list(ctx.get("title") or [])
        sentences_list = list(ctx.get("sentences") or [])
        paras: list[_Para] = []
        for title, sentences in zip(titles, sentences_list):
            sentences = list(sentences)
            body = _join_sentences(sentences)
            is_gold = title in gold_titles
            quote = ""
            if is_gold and sentences:
                sid = next((i for i in support_by_title[title] if 0 <= i < len(sentences)), 0)
                quote = str(sentences[sid]).strip()
            paras.append(_Para(title, body, is_gold, quote))
        records.append(_Record(
            id=str(d["id"]),
            question=d["question"],
            answer=d.get("answer", ""),
            answer_aliases=[],
            stratum=str(d.get("type", "") or "unknown"),
            paragraphs=paras,
        ))
    return records


_PARSERS = {"musique": _parse_musique, "2wiki": _parse_2wiki, "hotpotqa": _parse_hotpotqa}


# ---------------------------------------------------------------------------------------------------
# Deterministic stratified sampling
# ---------------------------------------------------------------------------------------------------
def _stratified_sample(records: list[_Record], n: int, seed: int) -> list[_Record]:
    """Proportionally stratified, seed-deterministic sample of ``n`` records.

    Groups by ``stratum``, allocates a per-stratum quota by largest-remainder (Hamilton) rounding, then
    picks that many within each stratum via a seeded shuffle. ``n >= len(records)`` returns all. Result is
    ordered by id for a stable downstream corpus/eval-set build."""
    total = len(records)
    if n >= total:
        return sorted(records, key=lambda r: r.id)

    groups: dict[str, list[_Record]] = {}
    for r in records:
        groups.setdefault(r.stratum, []).append(r)
    strata = sorted(groups)

    exact = {s: n * len(groups[s]) / total for s in strata}
    quotas = {s: int(math.floor(exact[s])) for s in strata}
    remainder = n - sum(quotas.values())
    # hand out the leftover to the largest fractional parts (tie-break by stratum name for determinism)
    for s in sorted(strata, key=lambda s: (-(exact[s] - quotas[s]), s))[:remainder]:
        quotas[s] += 1

    rng = random.Random(seed)
    chosen: list[_Record] = []
    for s in strata:
        group = sorted(groups[s], key=lambda r: r.id)
        k = min(quotas[s], len(group))
        idxs = list(range(len(group)))
        rng.shuffle(idxs)
        chosen.extend(group[i] for i in sorted(idxs[:k]))
    return sorted(chosen, key=lambda r: r.id)


# ---------------------------------------------------------------------------------------------------
# Conversion + write
# ---------------------------------------------------------------------------------------------------
def _dedupe(seq: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _to_eval_query(name: str, rec: _Record) -> EvalQuery:
    """Build the multi-hop EvalQuery for one record: id prefixed ``mh-<name>-`` (multi_hop bucket), gold
    labels = the slugs of its supporting paragraphs, one GoldPassage per gold paragraph."""
    gold = [p for p in rec.paragraphs if p.is_gold]
    relevant = _dedupe([_para_slug(p.title, p.text) for p in gold])
    return EvalQuery(
        id=f"mh-{name}-{rec.id}",
        question=rec.question,
        content_type="wiki",
        answer=rec.answer,
        answer_aliases=list(rec.answer_aliases),
        relevant_source_ids=relevant,
        gold_passages=[GoldPassage(source=_para_slug(p.title, p.text), quote=p.gold_quote) for p in gold],
        multi_hop=True,
        must_cite=True,
        no_answer_expected=False,
    )


def _build_corpus(records: list[_Record]) -> dict[str, str]:
    """Pooled open-retrieval corpus = union of ALL candidate paragraphs, deduped by slug (first wins)."""
    corpus: dict[str, str] = {}
    for rec in records:  # records already ordered by id
        for p in rec.paragraphs:
            fname = _para_slug(p.title, p.text)
            if fname not in corpus:
                corpus[fname] = _doc(p.title, p.text)
    return corpus


def prepare_dataset(
    name: str,
    *,
    n: int,
    seed: int,
    cache_dir: str,
    out_corpus_dir: str,
    out_queries_path: str,
    seed_k: int = 10,
) -> Manifest:
    """Prepare a bench slice of a public multi-hop QA dataset.

    Ensures the raw file is cached (download / parquet-convert if absent), parses it, takes a deterministic
    stratified sample of ``n`` questions, writes the pooled open-retrieval ``.md`` corpus into
    ``out_corpus_dir``, writes ``queries.yaml`` (the ``corpus_gen`` payload shape, ``seed_k=seed_k``) to
    ``out_queries_path``, persists ``<name>_manifest.json`` next to ``out_corpus_dir``, and returns the
    :class:`Manifest`. ``name`` must be one of ``musique`` / ``2wiki`` / ``hotpotqa``.
    """
    if name not in _PARSERS:
        raise ValueError(f"unknown dataset {name!r}; expected one of {sorted(_PARSERS)}")

    raw_path = _ensure_cached(name, cache_dir)
    records = _PARSERS[name](raw_path)
    sampled = _stratified_sample(records, n, seed)

    corpus = _build_corpus(sampled)
    queries = [_to_eval_query(name, rec) for rec in sampled]
    eval_set = EvalSet(corpus_snapshot=f"{name}-n{len(sampled)}-seed{seed}", seed_k=seed_k, queries=queries)

    # write corpus docs
    os.makedirs(out_corpus_dir, exist_ok=True)
    for fname, body in sorted(corpus.items()):
        with open(os.path.join(out_corpus_dir, fname), "w", encoding="utf-8") as fh:
            fh.write(body)

    # write queries.yaml (identical payload shape to corpus_gen.write_corpus)
    os.makedirs(os.path.dirname(out_queries_path) or ".", exist_ok=True)
    payload = {
        "corpus_snapshot": eval_set.corpus_snapshot,
        "seed_k": eval_set.seed_k,
        "queries": [q.model_dump(exclude_none=True) for q in eval_set.queries],
    }
    with open(out_queries_path, "w", encoding="utf-8") as fh:
        yaml.safe_dump(payload, fh, sort_keys=False, allow_unicode=True, width=100)

    # strata counts + manifest
    strata: dict[str, int] = {}
    for rec in sampled:
        strata[rec.stratum] = strata.get(rec.stratum, 0) + 1
    n_gold = sum(sum(1 for p in rec.paragraphs if p.is_gold) for rec in sampled)
    manifest = Manifest(
        dataset=name,
        seed=seed,
        n_questions=len(sampled),
        sampled_ids=[rec.id for rec in sampled],
        n_corpus_docs=len(corpus),
        n_gold_paras=n_gold,
        strata=strata,
    )

    manifest_path = os.path.normpath(os.path.join(out_corpus_dir, os.pardir, f"{name}_manifest.json"))
    os.makedirs(os.path.dirname(manifest_path) or ".", exist_ok=True)
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest.to_dict(), fh, indent=2, sort_keys=True)

    return manifest
