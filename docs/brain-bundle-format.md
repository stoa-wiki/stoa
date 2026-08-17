# The brain bundle format

A stoa **brain is a portable folder you own** — plain files on disk (or in S3), in open, documented
formats. The Postgres database is a **rebuildable cache** built *over* that folder, never the other
way around: you can delete it, move the folder to another machine, and rebuild the whole brain from
what's on disk. Nothing is trapped in a proprietary store.

This document specifies that on-disk format so you can read it, script against it, or rebuild it
yourself. It is sourced directly from the code that reads and writes bundles (see
[Source of truth](#source-of-truth)); if a detail here ever disagrees with the code, the code wins —
please file it as a bug.

---

## What's in a bundle

Everything for one brain lives under a single prefix, `brains/{brain_id}/`:

```
brains/{brain_id}/
├── brain.json                 # manifest: schema version, brain metadata, embedder, counts
├── graph/                     # the extracted knowledge, as JSON Lines (one record per line)
│   ├── sources.jsonl
│   ├── entity_types.jsonl     # the self-building canonical entity-type vocabulary
│   ├── relation_types.jsonl   # the self-building canonical relation-type vocabulary
│   ├── nodes.jsonl
│   ├── edges.jsonl
│   ├── claims.jsonl
│   ├── pages.jsonl
│   ├── events.jsonl
│   ├── chunks.jsonl           # optional (see "Rules")
│   └── graph.jsonld           # W3C JSON-LD standards view (derived; see "JSON-LD export")
├── wiki/                      # human-readable projection — plain markdown, opens in Obsidian
│   ├── entities/<slug>.md     # one page per concept (re-derived on import — see "Rules")
│   ├── answers/<slug>.md      # saved answers
│   ├── index.md               # catalog of pages
│   └── log.md                 # chronological change record
├── raw/<source_id>/<filename>            # the immutable original bytes you ingested
└── markdown/<source_id>/<filename>.*.md  # processed markdown (converted, and denoised if enabled)
```

The `wiki/`, `raw/`, and `markdown/` trees are meant for humans and for rebuild; the machine-readable
source of truth for the knowledge itself is `brain.json` + the `graph/*.jsonl` files. `graph/graph.jsonld`
is a **derived** standards view over that same graph (like the `wiki/` projection) — it is never read
back on import (see [JSON-LD export](#json-ld-export-a-w3c-standards-view)).

---

## `brain.json` — the manifest

A single JSON object (pretty-printed). It carries the schema version, the brain's own metadata, the
embedder the brain is pinned to, and row counts for a quick integrity check.

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | integer | Bundle format version (see [Rules](#rules-that-make-it-portable)). |
| `brain.id` | string (uuid) | The brain id (matches the folder). |
| `brain.name` | string | Brain name. |
| `brain.description` | string | Brain description (`""` if unset). |
| `brain.conventions` | string | Free-text curation conventions (`""` if unset). |
| `brain.auto_write` | boolean | Whether agent (MCP) writes auto-commit vs. queue for human review. |
| `brain.curation_shared` | boolean | Whether a write-grantee may run maintenance, or owner-only. |
| `brain.created_at` | string (ISO-8601) or null | When the brain was created. |
| `embedding.model_id` | string or null | The embedding model the brain is pinned to. |
| `embedding.dim` | integer or null | Embedding vector dimension. |
| `counts` | object | `{sources, nodes, edges, claims, pages, events, entity_types, relation_types}` at export time. |

> `counts.pages` counts **all** pages including derived entity pages; `graph/pages.jsonl` contains
> only the non-derived pages (see [Rules](#rules-that-make-it-portable)).

---

## Graph records (`graph/*.jsonl`)

Each file is [JSON Lines](https://jsonlines.org/): **one JSON object per line, UTF-8, no wrapping
array.** Read it line by line; skip blank lines. The files are listed here in **FK-safe import
order** — sources and nodes come before the edges and claims that reference them:

**`sources.jsonl`** — the documents you ingested.

| Field | Type | Notes |
|---|---|---|
| `id` | string (uuid) | |
| `title` | string | |
| `context_note` | string | Owner-supplied note about the source (`""` if none). |
| `description` | string | One-line generated summary (`""` if none). |
| `content_type` | string | Inferred genre/type hint (`""` if none). |
| `denoise_enabled` | boolean | Whether the denoised markdown is used. |
| `status` | string | e.g. `ingested`, `review`. |
| `ingested_at` | string (ISO-8601) or null | |
| `storage_key` | string | Provider-agnostic key of the raw original (see [Rules](#rules-that-make-it-portable)). |
| `converted_md_key` | string or null | Key of the converted markdown, or null. |
| `denoised_md_key` | string or null | Key of the denoised markdown, or null. |

**`entity_types.jsonl`** — the **self-building canonical entity-type vocabulary** (a reversible
mapping layer over the raw node labels). Imported **before** nodes (a node's `canonical_type_id` points
here). Embeddings are re-derived on import (see [Rules](#rules-that-make-it-portable)); `tenant_id` /
`brain_id` are stamped on import, never trusted from the bundle.

| Field | Type | Notes |
|---|---|---|
| `id` | string (uuid) | |
| `canonical_label` | string | The canonical type name (e.g. `Person`). |
| `definition` | string | One-line definition (`""` if none). |
| `status` | string | `seed` / `approved` / `proposed` / `merged`. |
| `merged_into_id` | string (uuid) or null | The survivor this entry was aliased into (the reversible alias chain), or null for a live survivor. Wired **only** to a target in the same brain on import (see [Rules](#rules-that-make-it-portable)). |
| `usage_count` | integer | How often the type has been seen (drives the ingest shortlist). |
| `aliases` | array of strings | Learned deterministic aliases. |
| `schema_org_type` | string or null | Optional schema.org term (for JSON-LD export). |
| `wikidata_qid` | string or null | Optional Wikidata QID. |
| `created_at` | string (ISO-8601) or null | |

**`relation_types.jsonl`** — the canonical **relation-type** vocabulary. Same shape as
`entity_types.jsonl`, **plus** the typical endpoint-type arrays:

| Field | Type | Notes |
|---|---|---|
| … | | All `entity_types.jsonl` fields above. |
| `domain_type_ids` | array of uuid, or null | Typical *source*-endpoint entity-type ids. Scoped to this brain's entity types on import (cross-brain ids dropped). |
| `range_type_ids` | array of uuid, or null | Typical *destination*-endpoint entity-type ids. Same scoping. |

> The `type_merge` (merge ledger) and `type_merge_suggestion` (review queue) tables are **instance-local
> operational state and are NOT carried** in the bundle. The consolidated *result* travels — via
> `merged_into_id` above and the nodes'/edges' canonical FKs — so a recipient gets the fully consolidated
> vocabulary. Un-doing the sender's past merges on the recipient's instance is not a portability goal;
> the who/why of each merge already travels on the `events.jsonl` (`kind: "curate"`) log.

**`nodes.jsonl`** — the entities (concepts) in the graph.

| Field | Type | Notes |
|---|---|---|
| `id` | string (uuid) | |
| `type` | string | The **raw** entity type straight from extraction (e.g. `person`) — never overwritten. |
| `name` | string | Canonical name. |
| `aliases` | array of strings | Alternate names. |
| `summary` | string | Short summary (`""` if none). |
| `canonical_type_id` | string (uuid) or null | FK into `entity_types.jsonl` — the node's canonical type, or null (reads fall back to the raw `type`). Brain-scoped on import: a reference to another brain's type is dropped (set null). |

**`edges.jsonl`** — the relationships between entities.

| Field | Type | Notes |
|---|---|---|
| `id` | string (uuid) | |
| `src_node_id` | string (uuid) | Source node. |
| `dst_node_id` | string (uuid) | Destination node. |
| `relation` | string | The **raw** relationship label straight from extraction — never overwritten. |
| `weight` | number | Edge weight. |
| `source_id` | string (uuid) or null | The source this edge came from, or null. |
| `canonical_relation_id` | string (uuid) or null | FK into `relation_types.jsonl`, or null (reads fall back to the raw `relation`). Brain-scoped on import like `canonical_type_id`. |
| `created_at` | string (ISO-8601) or null | |

**`claims.jsonl`** — the atomic facts attached to entities.

| Field | Type | Notes |
|---|---|---|
| `id` | string (uuid) | |
| `node_id` | string (uuid) | The entity this claim is about. |
| `text` | string | The claim text. |
| `source_id` | string (uuid) or null | The source this claim came from, or null. |
| `status` | string | e.g. `active`, `superseded`. |
| `contradicts` | string (uuid) or null | Another claim this one contradicts (self-reference), or null. |
| `created_at` | string (ISO-8601) or null | |
| `superseded_at` | string (ISO-8601) or null | When this claim was superseded, or null. |
| `superseded_by` | string (uuid) or null | The claim that superseded this one (self-reference — the knowledge-decision link), or null. |
| `chunk_id` | string (uuid) or null | The chunk the supporting quote came from, or null. Brain-scoped to null on import (the quote offsets stay valid against the re-derived chunk text). |
| `source_quote` | string or null | The exact verbatim substring from the chunk that backs this claim, or null. Restored verbatim. |
| `quote_start` | integer or null | Start char offset of `source_quote` within the chunk text, or null. |
| `quote_end` | integer or null | End char offset of `source_quote` within the chunk text, or null. |
| `source_verified` | boolean or null | Faithfulness verdict: `true` when the quote was located in the source, or null. |
| `valid_from` | string (ISO-8601) or null | Start of the claim's valid-time window, or null. |
| `valid_to` | string (ISO-8601) or null | End of the claim's valid-time window (null = still open), or null. |
| `valid_precision` | string or null | Granularity of the valid-time window, or null. |

**`pages.jsonl`** — non-derived wiki pages (today: saved answers). Entity pages are **not** here;
they are re-derived on import (see [Rules](#rules-that-make-it-portable)).

| Field | Type | Notes |
|---|---|---|
| `id` | string (uuid) | |
| `path` | string | Page path within `wiki/` (e.g. `answers/<slug>.md`). |
| `kind` | string | Page kind (non-derived, e.g. `answer`). |
| `body` | string | Markdown body. |

**`events.jsonl`** — the brain's change log (curation, ingest, decisions).

| Field | Type | Notes |
|---|---|---|
| `id` | string (uuid) | |
| `ts` | string (ISO-8601) or null | When the event happened. |
| `kind` | string | Event kind. |
| `summary` | string | Human-readable description (`""` if none). |
| `actor_id` | string (uuid) or null | Who performed the action, or null. Opaque and inert across instances: on import it is **kept only if it resolves to an existing local identity**, and actively set to **null** ("unattributed") otherwise — so a foreign-instance actor never dangles and an untrusted bundle can't attribute a decision to a stranger. The `summary` carries the reason regardless. |
| `seq` | integer or null | Per-brain monotonic sequence number (genesis = 0), or null on pre-seal legacy rows. |
| `prev_hash` | string or null | The prior sealed entry's `entry_hash`, or null at genesis. |
| `entry_hash` | string or null | This entry's hash, or null on pre-seal legacy rows. |

> The event log is a **tamper-evident hash chain**: each entry's `entry_hash` links to the previous
> entry's via `prev_hash`. The chain is recomputed and re-verified on import, so a doctored event (or a
> forged hash) is caught rather than trusted.

**`chunks.jsonl`** — per-chunk situating blurbs used by contextual retrieval. **Optional** (see
[Rules](#rules-that-make-it-portable)). Only the non-deterministic blurb is persisted; the chunk
**text and its embedding are re-derived** on import from the stored markdown.

| Field | Type | Notes |
|---|---|---|
| `source_id` | string (uuid) | The source the chunk belongs to. |
| `ordinal` | integer | The chunk's position within the source. |
| `context` | string | The situating blurb (`""` if none). |

---

## The `wiki/` projection

`wiki/` is a **human-readable, plain-markdown** view of the brain — it opens directly in Obsidian or
any editor. It follows the Open Knowledge Format (OKF) shape: a directory of markdown files, one
concept per file, a required `type` frontmatter field, and optional `index.md` / `log.md`. (One known
minor deviation: bodies keep Obsidian `[[wikilinks]]` rather than plain-markdown links.)

- `wiki/entities/<slug>.md` — one page per concept, with YAML frontmatter (`type`, `id`, `title`,
  `sources`, `created`, `updated`) and a body that keeps `[[wikilinks]]` between concepts. These are a
  **deterministic projection of the graph** and are re-rendered from it, not read back on import.
- `wiki/answers/<slug>.md` — saved answers (the non-derived pages from `pages.jsonl`), written
  verbatim.
- `wiki/index.md` — a catalog listing every page in the brain.
- `wiki/log.md` — a chronological (newest-first) record of changes, from the events.

---

## Raw + processed source files

The ingest pipeline stores each source's bytes so the brain is fully rebuildable from the folder:

- `raw/<source_id>/<filename>` — the **immutable original** you ingested.
- `markdown/<source_id>/<filename>.*.md` — the **processed markdown**: the converted-to-markdown form
  and, when denoising is enabled, the denoised form. On rebuild, chunks and embeddings are re-derived
  from this markdown.

---

## Rules that make it portable

- **Schema version.** The current bundle schema version is **1**. `brain.json.schema_version` records
  it; a rebuild refuses a version it doesn't understand rather than importing it wrong.
- **Derived pages are re-rendered, not read back.** Entity pages (page kind `entity`) are a
  deterministic projection of the graph. They are written into `wiki/entities/` for humans, but on
  import they are **re-rendered from the rebuilt graph** — never parsed back — so the graph stays the
  single source of truth. `pages.jsonl` therefore contains only the *non-derived* pages.
- **Embeddings are never serialized.** Embedding vectors are a **rebuildable cache**: they are
  recomputed on import (under the brain's pinned embedder) and are never written to the bundle. This
  keeps bundles small, diff-friendly, and independent of any particular embedding model's vector
  layout.
- **Storage keys are provider-agnostic.** Every stored path in the bundle (a source's
  `storage_key` / `converted_md_key` / `denoised_md_key`) is a **bare key** — not a
  `file://…` or `s3://bucket/…` URI. So the same bundle is portable across filesystem and S3: on
  import the keys are re-expanded into whatever the active storage provider uses. A bare key is left
  unchanged.
- **Nullable references serialize as explicit `null`.** A missing foreign key (e.g. a claim with no
  `source_id`, or `superseded_by`) is written as JSON `null`, so import can tell "intentionally
  absent" from "unknown."
- **Self-referencing claim links are wired in a second pass.** `claims.contradicts` and
  `claims.superseded_by` both point at *other claims*, so import inserts every claim first (with those
  fields null), then sets the links once all rows exist. Import order within `claims.jsonl` doesn't
  matter. A link is wired **only when its target claim belongs to the same brain being imported** — a
  reference to another brain's claim is dropped (left null), so an untrusted bundle can't cross-link
  into a foreign brain's graph.
- **`chunks.jsonl` is optional.** It was added with contextual retrieval. New bundles include it;
  older bundles omit it, and import degrades gracefully to a non-contextual rebuild (empty blurbs).
- **The vocabulary files are optional too.** `entity_types.jsonl` / `relation_types.jsonl` were added
  with the self-building vocabulary. A pre-vocabulary bundle omits them (and its nodes have no
  `canonical_type_id`); import degrades gracefully — the raw `type`/`relation` stays authoritative and
  the canonical FK backfills lazily on the next ingest.
- **Vocabulary references are brain-scoped on import.** Every canonical FK — a node's
  `canonical_type_id`, an edge's `canonical_relation_id`, a type's `merged_into_id`, and a relation's
  `domain_type_ids`/`range_type_ids` — is wired **only** to a vocabulary row in the same brain being
  imported; a reference to another brain's vocabulary is dropped (set null / removed). Same rule, and
  same reason, as the self-referencing claim links: an untrusted bundle can't point a type's alias
  chain, or a node's type, at a foreign brain's vocabulary. An id colliding with a different brain's
  vocabulary row is skipped, never re-parented.

---

## How to export

The brain **Settings** tab has an owner-only **Export** menu (visible only to the brain's owner) with
three one-click browser downloads, all working whether stoa runs locally or hosted:

- **Everything** — the full portable bundle (raw originals, processed markdown, wiki pages, and the
  knowledge-graph JSON) as a `.zip`, streamed as a file attachment (`format=zip`).
- **Just the knowledge graph** — the graph as **JSON-LD (RDF)** (`format=jsonld`; see
  [JSON-LD export](#json-ld-export-a-w3c-standards-view)).
- **Open Knowledge Format (OKF) bundle** — the wiki as a conformant OKF `.zip`, streamed as a file
  attachment (`format=okf`).

These map to `POST /api/brains/{brain_id}/export?format=zip|jsonld|okf|bundle`, all owner-only. The CLI
writes the bundle to the server's storage instead of streaming a download:

- **CLI** — run `stoa export <brain_id>` in the backend container:

  ```bash
  docker compose exec backend stoa export <brain_id>
  ```

  This uses the default `format=bundle` (equivalently, `POST …/export` with no `format`), which
  **writes the entire bundle into the brain's folder on the server** rather than returning a file.

To go the other way and rebuild Postgres from a bundle, use `stoa import <brain_id>` (CLI) or the
brain's rebuild action.

### JSON-LD export (a W3C standards view)

stoa exports the knowledge graph to **[W3C JSON-LD](https://www.w3.org/TR/json-ld11/)** — a mapping into
the wider linked-data / [schema.org](https://schema.org/) world for interop. JSON-LD is itself a **W3C
RDF 1.1** serialization, so this is how the graph "exports to W3C JSON-LD / RDF." It is **read-only** — a
mapping *over* the graph, not a new store (stoa does not use RDF/OWL/SPARQL internally) — and it comes two
ways, both **owner-only** (the same gate as the bundle export):

- **As a bundle artifact** — `graph/graph.jsonld` is written into the bundle on every export, alongside
  the lossless `graph/*.jsonl`. It is **derived** (a projection, like `wiki/`) and is never read back on
  import, so `graph/*.jsonl` stays the source of truth.
- **From the endpoint** — the same document is returned directly by

  ```
  POST /api/brains/{brain_id}/export?format=jsonld
  ```

The document is a JSON-LD graph (`@context` + `@graph`) with three prefixes: `schema:`
(`https://schema.org/`), `dcterms:` (`http://purl.org/dc/terms/`), and `stoa:` (`https://stoa.wiki/ns#`,
for terms with no standard equivalent). It contains:

- **Nodes** — each a typed resource (`@id: stoa:node/<id>`). Its canonical type maps to a **schema.org**
  term when one is known (`schema:Person`), otherwise to a stoa-namespace term (`stoa:<Type>`). Because
  the types are the consolidated canonical vocabulary, the output is clean and consistent (a merged type
  resolves to its survivor's mapping). Name/summary/aliases ride as `schema:name` / `schema:description` /
  `schema:alternateName`.
- **Edges** — relationship predicates on the subject node (`schema:worksFor`, or a `stoa:` predicate when
  the relation has no schema.org mapping), each pointing at the object node's `@id`.
- **Claims** — each a `schema:Claim` (`@id: stoa:claim/<id>`) about its entity (`schema:about` → the
  node), carrying the claim text (`schema:text`), its **provenance** (`schema:isBasedOn` → the
  `schema:CreativeWork` source it was extracted from), and, when the claim has been superseded, its
  **supersession** (`dcterms:isReplacedBy` → the claim that replaced it — the standard Dublin Core term).
  `stoa:status` records active/superseded, and `stoa:supersededAt` / `stoa:contradicts` ride when present.
- **Sources** — each a `schema:CreativeWork` (`@id: stoa:source/<id>`, `schema:name` = title), so a
  claim's provenance reference resolves within the document.

The default export (`format=bundle`, or omitting `format`) is the on-disk bundle described above (which
now includes `graph/graph.jsonld`).

---

## Source of truth

This format is defined by the code in `backend/stoa/bundle/`:

- **`layout.py`** — the on-disk layout, `SCHEMA_VERSION`, the graph-file order, which page kinds are
  derived, and the provider-agnostic key helpers.
- **`serialize.py`** — the exact record schema for each graph file (the `*_to_record` codecs), and the
  rule that embeddings are never serialized and nullable references serialize as explicit `null`.
- **`export.py`** — what gets written (`brain.json`, `graph/*.jsonl`, `graph/graph.jsonld`, the `wiki/`
  projection).
- **`rdf.py`** — the W3C JSON-LD serializer (`graph_to_jsonld`): the node/edge/claim → schema.org /
  Dublin Core / stoa-namespace mapping behind `graph/graph.jsonld` and `?format=jsonld`.
- **`okf.py`** — the Obsidian-native `wiki/` projection renderer (OKF-shaped markdown, one concept per
  file, kept in the on-disk bundle).
- **`okf_export.py`** — the strictly OKF-v0.2-conformant serializer behind the `format=okf` download
  (relative-markdown links + provenance frontmatter, for OKF-tool interop).
- **`importer.py`** — the rebuild: derived pages re-rendered, embeddings recomputed, and the
  second-pass wiring of the self-referencing claim links.
