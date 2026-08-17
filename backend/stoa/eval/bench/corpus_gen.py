"""Deterministic fact-graph benchmark corpus generator (the 2WikiMultiHopQA approach, personal-KB shape).

Emits a distractor-rich Markdown corpus + a bucketed ``queries_bench.yaml`` from a DECLARED fact-graph over
a fictional org ("Meridian"). Because we generate BOTH the document text and each gold ``quote`` from the SAME
sentence constant, every gold quote is a verbatim substring of its source doc (so ``passage_recall`` matches),
gold labels are exact, and answer leakage is impossible by construction. Fully deterministic (seeded; no
wall-clock / unseeded random), so the set is reproducible and safe to publish.

The six buckets (encoded by query-id prefix; the bench report groups by prefix):
* ``mh-``    multi-hop — the answer requires combining facts from ≥2 docs that don't co-occur lexically.
* ``alias-`` entity-resolution — the question uses a non-canonical surface form absent from the gold quote.
* ``temp-``  temporal/supersession — current vs as-of pairs; an old fact and its superseding value coexist.
* ``hn-``    hard-negative single-fact — the gold sits among topically-near, answer-free distractor specs.
* ``noans-`` unanswerable — on-topic but unsupported (a plausible same-type value exists for OTHER entities).
* ``ctrl-``  single-hop control — an easy lookup; the regression guard (a graph must not hurt these).

Distractors (fictional, non-probed entities) are added until the gold:distractor ratio is high enough that a
plain-vector top-k can no longer sweep every gold — the headroom the smart engine needs to show a win."""
from __future__ import annotations

import random
from dataclasses import dataclass

import yaml

from stoa.eval.fixtures import EvalQuery, EvalSet, GoldPassage
from stoa.eval.metrics import _normalize

# ---------------------------------------------------------------------------------------------------
# Protagonist fact-graph — sentence constants are reused verbatim in BOTH the doc body and the gold
# quote, so `quote in _normalize(doc)` is guaranteed. Edit a sentence in exactly one place.
# ---------------------------------------------------------------------------------------------------

# project-leads.md — canonical person → project (leadership only; NO datastore, so multi-hop must cross docs)
S_DANA_ORION = "Dana Okafor leads Orion."
S_BOB_VEGA = "Robert Chen leads Vega."
S_NAOKI_ATLAS = "Naoki Tanaka leads Atlas."
S_YUSUF_HELIOS = "Yusuf Demir leads Helios."

# reporting-lines.md — person → manager (reports-to only)
S_BOB_MGR = "Robert Chen reports to Priya Raman."
S_DANA_MGR = "Dana Okafor reports to Priya Raman."
S_NAOKI_MGR = "Naoki Tanaka reports to Priya Raman."
S_YUSUF_MGR = "Yusuf Demir reports to Dana Okafor."

# team-directory.md — alias ↔ canonical (bridging evidence for alias questions; NOT gold) + a decoy person
S_BOB_ALIAS = "Robert Chen goes by Bob, and in some documents he is written as R. Chen."
S_DANA_ALIAS = "Dana Okafor is sometimes recorded as D. Okafor."
S_PRIYA_ALIAS = "Priya Raman is occasionally written as P. Raman."
S_DECOY = "Bobby Tran is a support engineer on the Meridian help desk, unrelated to the platform projects."

# per-project datastore specs (single-hop datastore facts)
S_ORION_STORE = "Orion uses Aurora as its system of record, updated in Q3 2025."
S_VEGA_STORE = "Vega uses Redshift as its primary datastore."
S_VEGA_BUDGET = "The Vega team operates on a quarterly infrastructure budget of $180,000."
S_ATLAS_STORE = "Atlas is built on Neptune as its graph datastore."
S_HELIOS_STORE = "Helios uses OpenSearch for its search index."

# temporal / supersession — old value in a dated doc, current value in the spec
S_ORION_STORE_OLD = "Q1 2025 status: Orion's system of record was DynamoDB."
S_ONCALL_OLD = "In Q1 2025, Alice Moreau served as the Platform on-call lead."
S_ONCALL_NEW = "As of Q3 2025, Robert Chen is now the Platform on-call lead."

# nimbus — deliberately states NO datastore, NO budget, NO lead (unanswerable target)
S_NIMBUS = "Nimbus is an exploratory initiative focused on edge caching for Meridian's platform."


def _doc(title: str, sentences: list[str]) -> str:
    """A plain-Markdown doc body: an H1 title then one sentence per paragraph. No frontmatter (the eval
    corpus loader keys the Source on the filename). Sentences appear verbatim → gold quotes are substrings."""
    return f"# {title}\n\n" + "\n\n".join(sentences) + "\n"


# filename (== Source title, incl. .md) → body. These are the GOLD-bearing docs.
_PROTAGONIST_DOCS: dict[str, str] = {
    "project-leads.md": _doc("Meridian Project Leads",
                             [S_DANA_ORION, S_BOB_VEGA, S_NAOKI_ATLAS, S_YUSUF_HELIOS]),
    "reporting-lines.md": _doc("Meridian Reporting Lines",
                              [S_BOB_MGR, S_DANA_MGR, S_NAOKI_MGR, S_YUSUF_MGR]),
    "team-directory.md": _doc("Meridian Team Directory",
                             [S_BOB_ALIAS, S_DANA_ALIAS, S_PRIYA_ALIAS, S_DECOY]),
    "orion-spec.md": _doc("Orion Platform Specification", [S_ORION_STORE]),
    "vega-spec.md": _doc("Vega Platform Specification", [S_VEGA_STORE, S_VEGA_BUDGET]),
    "atlas-spec.md": _doc("Atlas Platform Specification", [S_ATLAS_STORE]),
    "helios-spec.md": _doc("Helios Platform Specification", [S_HELIOS_STORE]),
    "orion-q1-status.md": _doc("Orion Q1 2025 Status", [S_ORION_STORE_OLD]),
    "oncall-q1.md": _doc("Platform On-Call — Q1 2025", [S_ONCALL_OLD]),
    "oncall-q3.md": _doc("Platform On-Call — Q3 2025 Update", [S_ONCALL_NEW]),
    "nimbus-charter.md": _doc("Nimbus Charter", [S_NIMBUS]),
}


@dataclass
class _Q:
    """Compact query spec; ``golds`` is a list of (source_filename, verbatim_quote) pairs."""
    id: str
    question: str
    points: list[str]
    golds: list[tuple[str, str]]
    content_type: str = "knowledge"
    multi_hop: bool = False
    graph_dependent: bool = False
    named_thing: str | None = None
    temporal: bool = False
    no_answer_expected: bool = False


def _protagonist_queries() -> list[_Q]:
    """The bucketed question set over the protagonist fact-graph. Gold is derived from fact placement:
    a query names exactly the doc(s) carrying its load-bearing fact(s)."""
    qs: list[_Q] = []

    # ---- mh-: multi-hop (≥2 gold docs in DIFFERENT files; answer word absent from the question) ----
    # datastore of the project a person leads (person→project in project-leads, project→store in spec)
    for pid, lead_sent, store_doc, store_sent, ans in [
        ("atlas", S_NAOKI_ATLAS, "atlas-spec.md", S_ATLAS_STORE, "Neptune"),
        ("orion", S_DANA_ORION, "orion-spec.md", S_ORION_STORE, "Aurora"),
        ("vega", S_BOB_VEGA, "vega-spec.md", S_VEGA_STORE, "Redshift"),
        ("helios", S_YUSUF_HELIOS, "helios-spec.md", S_HELIOS_STORE, "OpenSearch"),
    ]:
        lead_name = lead_sent.split(" leads ")[0]
        proj = lead_sent.split(" leads ")[1].rstrip(".")
        qs.append(_Q(f"mh-{pid}-lead-datastore",
                     f"What datastore does the project that {lead_name} leads use?",
                     [ans], [("project-leads.md", lead_sent), (store_doc, store_sent)],
                     multi_hop=True, graph_dependent=True))
        # phrasing variant (still 2-hop) to broaden the bucket
        qs.append(_Q(f"mh-{pid}-lead-datastore-v2",
                     f"Which datastore does the project {lead_name} is responsible for rely on?",
                     [ans], [("project-leads.md", lead_sent), (store_doc, store_sent)],
                     multi_hop=True, graph_dependent=True))

    # who does the leader of PROJECT report to (project→lead in project-leads, lead→mgr in reporting-lines)
    for pid, lead_sent, mgr_sent, mgr in [
        ("vega", S_BOB_VEGA, S_BOB_MGR, "Priya Raman"),
        ("orion", S_DANA_ORION, S_DANA_MGR, "Priya Raman"),
        ("helios", S_YUSUF_HELIOS, S_YUSUF_MGR, "Dana Okafor"),
    ]:
        proj = lead_sent.split(" leads ")[1].rstrip(".")
        qs.append(_Q(f"mh-{pid}-lead-manager",
                     f"Who does the leader of the {proj} project report to?",
                     [mgr], [("project-leads.md", lead_sent), ("reporting-lines.md", mgr_sent)],
                     multi_hop=True, graph_dependent=True))

    # 3-hop: datastore of the project led by <person>'s manager
    qs.append(_Q("mh-yusuf-mgr-project-datastore",
                 "What datastore does the project led by Yusuf Demir's manager use?",
                 ["Aurora"],
                 [("reporting-lines.md", S_YUSUF_MGR), ("project-leads.md", S_DANA_ORION),
                  ("orion-spec.md", S_ORION_STORE)],
                 multi_hop=True, graph_dependent=True))

    # ---- alias-: entity-resolution (surface form absent from the answer-bearing gold quote) ----
    qs.append(_Q("alias-rchen-project", "Which project does R. Chen lead?", ["Vega"],
                 [("project-leads.md", S_BOB_VEGA)], named_thing="alias", graph_dependent=True))
    qs.append(_Q("alias-bob-project", "Which project does Bob lead?", ["Vega"],
                 [("project-leads.md", S_BOB_VEGA)], named_thing="alias", graph_dependent=True))
    qs.append(_Q("alias-bob-manager", "Who does Bob report to?", ["Priya Raman"],
                 [("reporting-lines.md", S_BOB_MGR)], named_thing="alias", graph_dependent=True))
    qs.append(_Q("alias-dokafor-project", "Which project does D. Okafor lead?", ["Orion"],
                 [("project-leads.md", S_DANA_ORION)], named_thing="alias", graph_dependent=True))
    qs.append(_Q("alias-dokafor-datastore",
                 "What datastore does the project D. Okafor leads use?", ["Aurora"],
                 [("project-leads.md", S_DANA_ORION), ("orion-spec.md", S_ORION_STORE)],
                 named_thing="alias", multi_hop=True, graph_dependent=True))
    qs.append(_Q("alias-rchen-oncall",
                 "Is R. Chen currently the Platform on-call lead?", ["Robert Chen"],
                 [("oncall-q3.md", S_ONCALL_NEW)], named_thing="alias", graph_dependent=True))

    # ---- temp-: temporal / supersession (current vs as-of pairs; both facts coexist in the corpus) ----
    qs.append(_Q("temp-orion-now", "What datastore does Orion use now?", ["Aurora"],
                 [("orion-spec.md", S_ORION_STORE)], temporal=True))
    qs.append(_Q("temp-orion-q1", "What datastore did Orion use as of Q1 2025?", ["DynamoDB"],
                 [("orion-q1-status.md", S_ORION_STORE_OLD)], temporal=True))
    qs.append(_Q("temp-orion-current-record", "What is Orion's current system of record?", ["Aurora"],
                 [("orion-spec.md", S_ORION_STORE)], temporal=True))
    qs.append(_Q("temp-orion-old-record", "What was Orion's system of record back in Q1 2025?",
                 ["DynamoDB"], [("orion-q1-status.md", S_ORION_STORE_OLD)], temporal=True))
    qs.append(_Q("temp-oncall-now", "Who is the Platform on-call lead now?", ["Robert Chen"],
                 [("oncall-q3.md", S_ONCALL_NEW)], temporal=True))
    qs.append(_Q("temp-oncall-q1", "Who was the Platform on-call lead as of Q1 2025?", ["Alice Moreau"],
                 [("oncall-q1.md", S_ONCALL_OLD)], temporal=True))

    # ---- hn-: hard-negative single fact (gold sits among topically-near, answer-free distractor specs) ----
    qs.append(_Q("hn-helios-datastore", "What datastore does Helios use?", ["OpenSearch"],
                 [("helios-spec.md", S_HELIOS_STORE)]))
    qs.append(_Q("hn-atlas-datastore", "Which datastore is Atlas built on?", ["Neptune"],
                 [("atlas-spec.md", S_ATLAS_STORE)]))
    qs.append(_Q("hn-vega-datastore", "What is Vega's primary datastore?", ["Redshift"],
                 [("vega-spec.md", S_VEGA_STORE)]))
    qs.append(_Q("hn-orion-spec-datastore",
                 "According to the Orion platform specification, what datastore does Orion use?",
                 ["Aurora"], [("orion-spec.md", S_ORION_STORE)]))
    qs.append(_Q("hn-vega-budget", "What is Vega's quarterly infrastructure budget?", ["$180,000"],
                 [("vega-spec.md", S_VEGA_BUDGET)]))

    # ---- noans-: unanswerable (on-topic, unsupported; a plausible same-type value exists elsewhere) ----
    qs.append(_Q("noans-nimbus-budget", "What is the annual budget of the Nimbus project?", [],
                 [], no_answer_expected=True))
    qs.append(_Q("noans-nimbus-datastore", "What datastore does Nimbus use?", [], [],
                 no_answer_expected=True))
    qs.append(_Q("noans-nimbus-lead", "Who leads the Nimbus project?", [], [],
                 no_answer_expected=True))
    qs.append(_Q("noans-meridian-headcount", "What is Meridian's total headcount?", [], [],
                 no_answer_expected=True))

    # ---- ctrl-: single-hop control (easy; the regression guard — a graph must not hurt these) ----
    qs.append(_Q("ctrl-atlas-lead", "Who leads Atlas?", ["Naoki Tanaka"],
                 [("project-leads.md", S_NAOKI_ATLAS)]))
    qs.append(_Q("ctrl-vega-datastore", "What datastore does Vega use?", ["Redshift"],
                 [("vega-spec.md", S_VEGA_STORE)]))
    qs.append(_Q("ctrl-dana-manager", "Who does Dana Okafor report to?", ["Priya Raman"],
                 [("reporting-lines.md", S_DANA_MGR)]))
    qs.append(_Q("ctrl-helios-lead", "Who leads Helios?", ["Yusuf Demir"],
                 [("project-leads.md", S_YUSUF_HELIOS)]))

    return qs


# ---------------------------------------------------------------------------------------------------
# Distractors — fictional, non-probed entities (disjoint name pools) so they NEVER answer a real
# question, but add topically-near noise so plain-vector top-k can't trivially sweep the gold.
# ---------------------------------------------------------------------------------------------------

_FAKE_PEOPLE = [
    "Lena Vogt", "Marco Silva", "Aisha Bello", "Tom Nyberg", "Wei Zhang", "Sofia Marino",
    "Omar Haddad", "Greta Lindqvist", "Diego Ramos", "Hana Kim", "Ivan Petrov", "Zoe Clarke",
    "Mateo Rossi", "Fatima Noor", "Erik Solberg", "Nadia Farouk", "Liam Walsh", "Yuki Sato",
    "Camila Reyes", "Anders Berg", "Rania Aziz", "Felix Braun", "Mila Novak", "Sanjay Rao",
]
_FAKE_PROJECTS = [
    "Zephyr", "Quasar", "Lumen", "Pascal", "Cobalt", "Solstice", "Meridian-Edge", "Draco",
    "Vertex", "Halcyon", "Onyx", "Perigee", "Talon", "Cirrus", "Basalt", "Marlin",
    "Juniper", "Kestrel", "Nomad", "Pyxis", "Sable", "Torrent", "Umbra", "Wren",
]
_FAKE_STORES = [
    "Cassandra", "Firestore", "CockroachDB", "Bigtable", "Cosmos DB", "ClickHouse", "MongoDB",
    "ScyllaDB", "TimescaleDB", "FoundationDB", "SingleStore", "Couchbase", "RocksDB", "Yugabyte",
]
_FAKE_TEAMS = ["Payments", "Growth", "Insights", "Reliability", "Discovery", "Ledger", "Mobile", "Trust"]
_GENRES = ["spec", "directory", "status", "email", "wiki"]


def _distractor_docs(n: int, rng: random.Random) -> dict[str, str]:
    """Generate ``n`` short, deterministic distractor docs about fictional non-probed entities. Uses
    disjoint name pools (no protagonist person/project/datastore), so a distractor can never be gold."""
    docs: dict[str, str] = {}
    i = 0
    while len(docs) < n:
        proj = _FAKE_PROJECTS[i % len(_FAKE_PROJECTS)]
        store = rng.choice(_FAKE_STORES)
        person = rng.choice(_FAKE_PEOPLE)
        team = rng.choice(_FAKE_TEAMS)
        genre = _GENRES[i % len(_GENRES)]
        fname = f"distractor-{i:03d}-{proj.lower().replace(' ', '-')}-{genre}.md"
        if genre == "spec":
            body = _doc(f"{proj} Platform Specification",
                        [f"{proj} uses {store} as its primary datastore.",
                         f"{proj} is maintained by the {team} team."])
        elif genre == "directory":
            body = _doc(f"{team} Team Directory",
                        [f"{person} works on the {team} team.",
                         f"{person} contributes to the {proj} initiative."])
        elif genre == "status":
            body = _doc(f"{proj} Status Update",
                        [f"The {proj} project migrated to {store} this quarter.",
                         f"{person} is the current {proj} lead."])
        elif genre == "email":
            body = _doc(f"Re: {proj} planning",
                        [f"{person} proposed adopting {store} for {proj}.",
                         f"The {team} team will review the {proj} roadmap."])
        else:  # wiki
            body = _doc(f"{proj} Notes",
                        [f"{proj} is a {team}-team initiative using {store}.",
                         f"See {person} for {proj} onboarding."])
        docs[fname] = body
        i += 1
    return docs


_SIZE_DISTRACTORS = {"small": 32, "mid": 56, "medium": 96, "large": 176}


def _to_eval_query(q: _Q) -> EvalQuery:
    """Build a validated EvalQuery from a compact _Q (gold quotes carried through verbatim)."""
    return EvalQuery(
        id=q.id,
        question=q.question,
        content_type=q.content_type,
        relevant_source_ids=[src for src, _ in q.golds],
        expected_answer_points=list(q.points),
        must_cite=not q.no_answer_expected,
        named_thing=q.named_thing,  # type: ignore[arg-type]
        graph_dependent=q.graph_dependent,
        no_answer_expected=q.no_answer_expected,
        temporal=q.temporal,
        multi_hop=q.multi_hop,
        gold_passages=[GoldPassage(source=src, quote=quote) for src, quote in q.golds],
    )


def generate(size: str = "medium", seed: int = 7) -> tuple[dict[str, str], EvalSet]:
    """Generate the benchmark: ``(docs, eval_set)``.

    ``docs`` maps filename → Markdown body (protagonist gold docs + fictional distractors). ``eval_set``
    is the bucketed question set (``seed_k=5`` — small k so retrieval must discriminate, not just dump).
    Deterministic: same ``(size, seed)`` → identical output. Distractor count scales with ``size``.
    """
    if size not in _SIZE_DISTRACTORS:
        raise ValueError(f"unknown size {size!r}; expected one of {sorted(_SIZE_DISTRACTORS)}")
    rng = random.Random(seed)
    docs: dict[str, str] = dict(_PROTAGONIST_DOCS)
    docs.update(_distractor_docs(_SIZE_DISTRACTORS[size], rng))
    queries = [_to_eval_query(q) for q in _protagonist_queries()]
    eval_set = EvalSet(corpus_snapshot=f"bench-{size}-seed{seed}", seed_k=5, queries=queries)
    return docs, eval_set


def _design_note(docs: dict[str, str], eval_set: EvalSet, size: str, seed: int) -> str:
    """Provenance note written as `_DESIGN.md` (leading `_` → skipped by ingest, so it never leaks)."""
    n_gold = len(_PROTAGONIST_DOCS)
    n_distract = len(docs) - n_gold
    by_bucket: dict[str, int] = {}
    for q in eval_set.queries:
        b = q.id.split("-", 1)[0]
        by_bucket[b] = by_bucket.get(b, 0) + 1
    lines = [
        "# Bench corpus — DESIGN / provenance (NOT ingested; leading underscore is skipped)",
        "",
        f"Generated by stoa.eval.bench.corpus_gen (size={size}, seed={seed}). Deterministic + license-clean.",
        "",
        f"- gold-bearing docs: {n_gold}",
        f"- distractor docs: {n_distract}  (distractor:gold ≈ {n_distract / n_gold:.1f}:1)",
        f"- total docs: {len(docs)}",
        f"- queries: {len(eval_set.queries)}  (seed_k={eval_set.seed_k})",
        "- queries per bucket: " + ", ".join(f"{k}={v}" for k, v in sorted(by_bucket.items())),
        "",
        "Buckets are honesty-gated at run time: any hard-bucket (mh/alias/temp/hn) question the plain-vector",
        "baseline already solves is excluded from the headline (see stoa.eval.bench.runner.honesty_gate).",
    ]
    return "\n".join(lines) + "\n"


def write_corpus(out_dir: str, queries_path: str, *, size: str = "medium", seed: int = 7) -> None:
    """Generate + write the corpus `.md` docs (+ `_DESIGN.md`) into ``out_dir`` and the eval set to
    ``queries_path`` (YAML the loader accepts). Deterministic; overwrites existing files."""
    import os

    docs, eval_set = generate(size=size, seed=seed)
    os.makedirs(out_dir, exist_ok=True)
    for fname, body in docs.items():
        with open(os.path.join(out_dir, fname), "w") as fh:
            fh.write(body)
    with open(os.path.join(out_dir, "_DESIGN.md"), "w") as fh:
        fh.write(_design_note(docs, eval_set, size, seed))
    payload = {
        "corpus_snapshot": eval_set.corpus_snapshot,
        "seed_k": eval_set.seed_k,
        "queries": [q.model_dump(exclude_none=True) for q in eval_set.queries],
    }
    os.makedirs(os.path.dirname(queries_path) or ".", exist_ok=True)
    with open(queries_path, "w") as fh:
        yaml.safe_dump(payload, fh, sort_keys=False, allow_unicode=True, width=100)
