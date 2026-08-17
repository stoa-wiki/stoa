# stoa MCP tools — reference

> Generated from the live tool surface (docs/connect/mcp-surface.json). Do not hand-edit.

## `stoa_ask` (read-only)

Ask a question about your brain's knowledge. Returns a cited, synthesized answer, plus a `sources[]` block whose entries carry a resolvable `stoa_url` deep-link (render as a 'view in stoa' link) and an optional gap-note. Use this for almost any question.

| Param | Type | Required | Notes |
|---|---|---|---|
| `question` | string | yes |  |
| `brain` | string | no |  |
| `detail` | string | no |  |
| `include_trace` | boolean | no |  |

## `stoa_list_brains` (read-only)

List the brains you can access (name + id).

## `stoa_lookup_entity` (read-only)

Look up one entity in a brain: its claims and relationships as structured facts. Use detail='full' for superseded history + more links.

| Param | Type | Required | Notes |
|---|---|---|---|
| `name` | string | yes |  |
| `brain` | string | no |  |
| `detail` | string | no |  |

## `stoa_ingest_document` (write)

Add a document to a brain. Staged for your review unless the brain opts into auto-write. Returns a job id to poll with stoa_ingest_status.

BEST WAY — point at a file: pass `path` = the file's path on THIS machine (PDF, Word, markdown, text…). When stoa runs locally (stdio) it reads the file directly — any size, nothing pasted. When stoa is remote, it returns a one-click upload link (the user finishes in their browser) — do NOT read or convert the file yourself; just relay the returned message so stoa processes the original with full fidelity.
OR pass `content` = document TEXT you already have (any client, local or remote).
`file_uri` is an advanced internal storage key, NOT a filesystem path — leave it unset.

| Param | Type | Required | Notes |
|---|---|---|---|
| `path` | string | no |  |
| `content` | string | no |  |
| `file_uri` | string | no |  |
| `title` | string | no |  |
| `brain` | string | no |  |
| `source_note` | string | no |  |

## `stoa_ingest_status` (read-only)

Check an ingest job: status, stage, whether it awaits your review, errors.

| Param | Type | Required | Notes |
|---|---|---|---|
| `job_id` | string | yes |  |
| `brain` | string | no |  |
