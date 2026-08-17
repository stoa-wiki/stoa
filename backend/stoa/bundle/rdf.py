"""The standards (W3C JSON-LD) export: export-only, owner-gated.

A **JSON-LD** serializer OVER the existing graph. Each node's canonical entity-type is mapped to its
optional `schema_org_type` (→ a schema.org term); an unmapped type (or a legacy node with no canonical
FK) falls back to a stoa-namespace term. Edges ride as relationship predicates on the subject node,
grouped by the canonical relation's schema/stoa term. Each **claim** rides as a `schema:Claim`
statement about its entity (`schema:about`), carrying its **provenance** (`schema:isBasedOn` → the
`schema:CreativeWork` source it was extracted from) and, where present, its **supersession**
(`dcterms:isReplacedBy` → the claim that replaced it — the W3C Dublin Core term for supersession).
This is a pure MAPPING over the data the vocabulary layer already produces — stoa does NOT adopt RDF/OWL/SPARQL internally
(the REFUSE list stands). It is clean precisely because the vocabulary layer gives consistent canonical types: a merged
type resolves through its `merged_into_id` alias chain to the survivor's schema mapping, so the exported
graph is typed by the consolidated vocabulary. JSON-LD is itself a W3C RDF 1.1 serialization, so the
graph "exports to W3C JSON-LD / RDF" via this one artifact.

Read-only: takes a Session + brain_id and returns a JSON-LD document (a dict). No DB writes; no LLM.
This is served two ways, both OWNER-gated (require_brain_owner): (1) as a bundle artifact,
`graph/graph.jsonld`, written alongside the lossless `graph/*.jsonl` on every export (see export.py);
(2) directly by the route `POST /brains/{id}/export?format=jsonld`."""
from __future__ import annotations

import re
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from stoa.models import Claim, Edge, Node, Source
from stoa.vocab_models import EntityType, RelationType

SCHEMA_NS = "https://schema.org/"
STOA_NS = "https://stoa.wiki/ns#"
# Dublin Core Terms — the standard vocabulary for the supersession link (dcterms:isReplacedBy is
# "A related resource that supplants, displaces, or supersedes the described resource"), so a claim's
# knowledge-decision history rides on a recognized RDF term rather than a stoa-only one.
DCTERMS_NS = "http://purl.org/dc/terms/"

_LOCALNAME_RE = re.compile(r"[^0-9A-Za-z]+")
_SCHEMA_LOCALNAME_RE = re.compile(r"^[0-9A-Za-z]+$")


def _localname(label: str | None) -> str:
    """Sanitize a free-text label into a URI-safe local name for a stoa-namespace term:
    'works at' → 'works_at', 'CVE / weakness' → 'CVE_weakness'. Empty → 'Thing' (the generic anchor)."""
    s = _LOCALNAME_RE.sub("_", (label or "").strip()).strip("_")
    return s or "Thing"


def _valid_schema_localname(value: str | None) -> bool:
    """Injection guard (B/F5): a schema.org term localname is alphanumeric (Person, CreativeWork, worksFor,
    3DModel). Reject anything else (spaces, quotes, slashes, control chars, injected markup) so a crafted
    or imported `schema_org_type` can't be emitted as `schema:<value>` verbatim into the JSON-LD @type
    (a @type-injection); such a value falls back to the safe stoa-namespace localname path instead."""
    return bool(value) and _SCHEMA_LOCALNAME_RE.match(value) is not None


def _node_uri(node_id: uuid.UUID) -> str:
    return f"stoa:node/{node_id}"


def _source_uri(source_id: uuid.UUID) -> str:
    return f"stoa:source/{source_id}"


def _claim_uri(claim_id: uuid.UUID) -> str:
    return f"stoa:claim/{claim_id}"


class _Vocab:
    """Resolve a brain's vocab (entity_type OR relation_type) through the `merged_into_id` alias chain to
    the SURVIVOR, then expose its schema.org / stoa term. Loads the brain's vocab ONCE (no per-id query);
    cycle-guarded like vocab.resolve_type. Consumes F1's semantics; does not modify vocab.py."""

    def __init__(self, session: Session, brain_id: uuid.UUID, model):
        rows = list(session.execute(select(model).where(model.brain_id == brain_id)).scalars())
        self._by_id = {r.id: r for r in rows}

    def _survivor(self, type_id: uuid.UUID | None):
        cur = self._by_id.get(type_id) if type_id else None
        seen: set[uuid.UUID] = set()
        while cur is not None and cur.merged_into_id is not None and cur.id not in seen:
            seen.add(cur.id)
            cur = self._by_id.get(cur.merged_into_id)
        return cur

    def term(self, type_id: uuid.UUID | None, *, raw_label: str) -> str:
        """The JSON-LD type/predicate term for a canonical id: the SURVIVOR's schema.org term when
        mapped (`schema:<schema_org_type>`), else a stoa-namespace term from the survivor's canonical
        label, else — for an unmapped/absent canonical FK — the raw label in the stoa namespace."""
        survivor = self._survivor(type_id)
        if survivor is not None:
            # Only a VALID schema.org localname is emitted verbatim as `schema:<value>`; a crafted
            # schema_org_type falls back to the safe stoa-namespace localname (no @type injection).
            if _valid_schema_localname(survivor.schema_org_type):
                return f"schema:{survivor.schema_org_type}"
            return f"stoa:{_localname(survivor.canonical_label)}"
        return f"stoa:{_localname(raw_label)}"


def graph_to_jsonld(session: Session, brain_id: uuid.UUID) -> dict:
    """Serialize brain `brain_id`'s knowledge graph to a JSON-LD document (a dict). Nodes become typed
    JSON-LD objects; outgoing edges become relationship predicates on the subject node; each claim
    becomes a schema:Claim statement carrying its provenance (schema:isBasedOn → the source it came
    from) and, where present, its supersession (dcterms:isReplacedBy → the claim that replaced it).
    Sources ride as schema:CreativeWork resources so a claim's provenance reference resolves within
    the document. Pure read-only MAPPING over data F already produces — no DB writes, no LLM."""
    entity_vocab = _Vocab(session, brain_id, EntityType)
    relation_vocab = _Vocab(session, brain_id, RelationType)

    nodes = list(session.execute(
        select(Node).where(Node.brain_id == brain_id).order_by(Node.name)).scalars())
    edges = list(session.execute(
        select(Edge).where(Edge.brain_id == brain_id)).scalars())
    sources = list(session.execute(
        select(Source).where(Source.brain_id == brain_id).order_by(Source.title)).scalars())
    claims = list(session.execute(
        select(Claim).where(Claim.brain_id == brain_id).order_by(Claim.created_at, Claim.id)).scalars())

    node_objects: dict[uuid.UUID, dict] = {}
    graph: list[dict] = []
    for n in nodes:
        obj = {
            "@id": _node_uri(n.id),
            "@type": entity_vocab.term(n.canonical_type_id, raw_label=n.type or "entity"),
            "schema:name": n.name,
        }
        if n.summary:
            obj["schema:description"] = n.summary
        if n.aliases:
            obj["schema:alternateName"] = list(n.aliases)
        node_objects[n.id] = obj
        graph.append(obj)

    # Edges → relationship predicates on the subject node (grouped by predicate → list of object refs).
    # Only edges whose BOTH endpoints are nodes in this graph are emitted (a dangling edge is skipped).
    for e in edges:
        subj = node_objects.get(e.src_node_id)
        if subj is None or e.dst_node_id not in node_objects:
            continue
        predicate = relation_vocab.term(e.canonical_relation_id, raw_label=e.relation or "related")
        subj.setdefault(predicate, []).append({"@id": _node_uri(e.dst_node_id)})

    # Sources → schema:CreativeWork resources (so a claim's schema:isBasedOn reference resolves).
    for s in sources:
        src_obj = {"@id": _source_uri(s.id), "@type": "schema:CreativeWork", "schema:name": s.title}
        if s.description:
            src_obj["schema:description"] = s.description
        graph.append(src_obj)

    # Claims → schema:Claim statements about their entity, carrying provenance + supersession.
    for c in claims:
        claim_obj = {
            "@id": _claim_uri(c.id),
            "@type": "schema:Claim",
            "schema:text": c.text,
            "schema:about": {"@id": _node_uri(c.node_id)},
            "stoa:status": c.status,
        }
        if c.source_id is not None:           # provenance: the source this claim was extracted from
            claim_obj["schema:isBasedOn"] = {"@id": _source_uri(c.source_id)}
        if c.superseded_by is not None:       # supersession: the claim that replaced this one
            claim_obj["dcterms:isReplacedBy"] = {"@id": _claim_uri(c.superseded_by)}
        if c.superseded_at is not None:
            claim_obj["stoa:supersededAt"] = c.superseded_at.isoformat()
        if c.contradicts is not None:         # the contradiction link (a parallel knowledge-decision edge)
            claim_obj["stoa:contradicts"] = {"@id": _claim_uri(c.contradicts)}
        graph.append(claim_obj)

    return {
        "@context": {
            "schema": SCHEMA_NS,
            "stoa": STOA_NS,
            "dcterms": DCTERMS_NS,
        },
        "@graph": graph,
    }
