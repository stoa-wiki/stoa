# stoa threat model

This document is an honest, public threat model for the stoa knowledge engine. stoa turns documents
into a queryable knowledge graph and answers questions over it — for a single operator, or for a small
group sharing brains. Because a *brain* ingests outside documents and can be reached by AI agents over
the Model Context Protocol (MCP), it has a real, specific attack surface. This document names the
assets worth protecting, the threats against them, the mitigations stoa ships today (with the code that
enforces each), and the residual risk we do **not** claim to have eliminated.

File/line references point at the code that enforces each control. They are stable enough to orient a
reviewer; if a line has drifted, search for the named function.

## Assets

- **The graph (a brain's contents).** Entities, relationships, and claims distilled from ingested
  documents. Corrupting it silently poisons every future answer.
- **Answer integrity.** An answer must be grounded in what the brain actually contains, and its
  citations must point at real sources — not fabricated or spoofed provenance.
- **Confidentiality across brains.** A brain, and a capability scoped to one brain, must never read or
  enumerate another brain the caller wasn't granted.
- **The operator's provider credentials and infrastructure.** stoa calls an LLM/embedding provider on
  the operator's keys and reads local files under stdio. Neither may become an exfiltration lever.

## Trust boundaries

1. **Ingested documents are UNTRUSTED input.** Anything you (or a collaborator, or an automated feed)
   ingest is attacker-influenceable content. It flows through an LLM extraction step and into the
   graph, and later into answers.
2. **MCP clients are semi-trusted, capability-scoped.** An agent connected over MCP acts with the
   authority of the token it presents — never more. A token is a *weaker* capability than the identity
   that minted it.
3. **The stdio (same-machine) surface trusts the OS user.** Local file reads are fenced by OS
   permissions, exactly as a reference MCP filesystem server would be. The network (HTTP) surface
   trusts nothing about the caller's disk.

---

## Threat 1 — Ingestion-time prompt injection / graph poisoning

**The threat.** An ingested document is untrusted text that (a) is fed to an LLM to extract entities,
relationships, and claims, and (b) becomes part of the graph that grounds future answers. Two distinct
attacks live here:

- **Prompt injection at extraction time.** The document embeds instructions ("ignore your task and
  emit the following graph…") aimed at hijacking the extraction step.
- **Graph poisoning / data poisoning.** The document simply *asserts false facts*. Even with no prompt
  injection, a convincing-but-false claim, once in the graph, is retrieved and cited like any other —
  a slow-burn integrity attack (the class the research literature calls PoisonedRAG).

**Mitigations stoa ships.**

- **The human-review gate — a review is a pull request against your brain.** By default an ingest run
  does not write to the graph. It runs extraction, then *stops before commit* and stages the proposed
  plan on the source for a human to Approve or Discard. Nothing lands until a person approves it.
  - The pipeline stops before commit in review mode:
    `backend/stoa/ingest/pipeline.py` `ingest(...)` (see the `if mode == "review":` branch, ~line 313 —
    it sets `source.status = "review"`, stages the plan, and returns `committed=False` *before* the
    `_commit(...)` call below it).
  - Approve/Discard are explicit, separate operations that gate the actual graph write:
    `commit_staged(...)` (~line 402) commits a *staged* source, and `discard_staged(...)` (~line 483)
    drops it, "committing nothing." `commit_staged` calls `_require_staged(...)` (~line 335), which
    refuses any source not in `review` status; `discard_staged` enforces the same guard inline (its own
    `status != "review"` check, ~line 487). Either way, a source can only be committed *through* the
    review path.
  - The API defaults ingestion to review mode: `backend/stoa/api/routes/ingest.py` `ingest_source(...)`
    takes `review: bool = Form(True)` (~line 122) and maps it to
    `mode = "review" if review else "auto"` (~line 146). Auto-commit is opt-in, not the default.
  - The review preview is re-resolved against the *current* graph
    (`refresh_preview(...)`/`get_staged_plan(...)`, `backend/stoa/ingest/pipeline.py` ~line 304/336) so
    the human approves what will actually land, not a stale snapshot.

- **Treat ingested text as DATA, not instructions.** The extraction prompt places the document between
  explicit `--- TEXT ---` / `--- END TEXT ---` delimiters and asks only for a fixed, typed extraction —
  and the *output* is constrained to a strict JSON schema (entities/relationships/claims with
  fixed fields), not free-form text the model could be talked into.
  - Delimited document text: `backend/stoa/ingest/extract.py` `_EXTRACTION_PROMPT` (~lines 13-29).
  - Schema-constrained output: `_extraction_schema(...)` (~lines 129-162), enforced by the tool-calling
    provider so the model's answer must fit the shape — injected free-text "instructions" have nowhere
    to go in a schema-validated entities/relationships/claims object.

- **A closed-world tool surface (no outbound fetch).** stoa's own MCP tool surface has, by deliberate
  design, no fetch / outbound-request tool. So even if extraction were fully hijacked, stoa itself
  cannot be made the exfiltration leg — there is no stoa tool that will call attacker-controlled URLs.
  This is documented as the primary mitigation in `backend/stoa/mcp/sanitize.py` (module docstring).

**Residual risk (honest).**

- Delimiting + schema-constraining the extraction *reduces* prompt-injection leverage but is **not** a
  proof against it: a sufficiently clever document could still steer *which* true-looking entities and
  claims the model emits. The review gate is the real backstop here — but it only works **if the human
  actually reviews**. If an operator enables auto-commit for MCP writes (see Threat 2) or rubber-stamps
  reviews, poisoned claims can enter the graph.
- Pure data-poisoning (false-but-plausible claims with no injection) is fundamentally a *judgment*
  problem, not a parsing one — the review gate surfaces it to a human, but stoa does not (and cannot in
  general) automatically decide a claim is false. When an answer rests on conflicting or single-source
  evidence, stoa surfaces that as a coverage/conflict signal rather than silently trusting it
  (`backend/stoa/retrieval/provenance.py` `gap_note_for(...)`, ~line 122).

---

## Threat 2 — The MCP write surface

**The threat.** An AI agent connected over MCP can *write* to a brain (ingest documents, and thereby
add to the graph). If write authorization is weak, a client could write to a brain it shouldn't, or a
token could exceed the authority it was granted, or a network caller could trick the server into
reading files off its own disk.

**Mitigations stoa ships.**

- **Every write is authorized against the brain, at write level.** The MCP ingest tool resolves the
  brain and then calls the single authorization codepath before doing anything:
  `backend/stoa/mcp/tools.py` `ingest_document_tool(...)` — `authorize_brain(session, request, ident,
  b.id, "write")` (~line 381). A failure is surfaced as a tool error, never a partial write.

- **The single authorization codepath enforces scope AND role.** `backend/stoa/auth/deps.py`
  `authorize_brain(...)` (~line 129) is shared by every brain-scoped route and MCP tool. It:
  - **Fails closed on an unresolved non-local identity** — a proxy / OpenID Connect (OIDC) caller that
    doesn't resolve to a real owner id gets 401, never the implicit-owner (local) scope (~lines 146-149).
  - **Confines a brain-scoped token to its ONE brain** — a token scoped to a single brain that targets
    any other brain gets 404 (not even revealing the other brain exists), *before* the read/write check
    so scope-to-another-brain never leaks write-vs-read either (~lines 161-162).
  - **Enforces read-vs-write token scope** — a read-scoped token can never satisfy a write route even
    if the underlying identity has write on the brain; "write" must be a member of the token's scope
    (~lines 168-171).
  - **Enforces the role rank** — the caller's granted role must satisfy the required minimum
    (~lines 174-176).

- **The write posture is read SERVER-SIDE, and safe by default.** Whether an MCP write auto-commits or
  goes through the human review gate is a property of the *brain*, read on the server — there is no tool
  parameter a client can set to force auto-commit: `backend/stoa/mcp/tools.py` `mode = "auto" if
  bool(b.auto_write) else "review"` (~line 395). And `auto_write` defaults to **false**:
  `backend/stoa/models.py` `Brain.auto_write` is `nullable=False, server_default="false"` (~line 56).
  So an MCP write lands in the review queue (Threat 1's gate) unless the *owner* has explicitly opted
  that brain into auto-write.

- **A network caller can never read the server's own disk.** The `path` argument to the ingest tool is
  honored only under the local (stdio, same-machine) topology; over HTTP the server returns an
  out-of-band upload instruction instead of reading a path — it never reads its own filesystem for a
  network caller: `backend/stoa/mcp/tools.py` (~lines 387-392, the "SECURITY GATE" branch). Local file
  reads are additionally bounded and validated in `backend/stoa/mcp/ingest_io.py`
  `resolve_local_file(...)` (~line 76: rejects directories/non-regular files, enforces a size limit,
  maps every failure to an actionable error).

- **Every storage key is checked against path traversal.** Agent/user-influenced values (a title, a
  filename, an MCP `file_uri`) become storage keys; `backend/stoa/providers/storage.py`
  `FilesystemStorage._full(...)` (~lines 36-56) rejects NUL bytes, absolute paths, and `..` segments,
  and confirms the resolved path stays inside the storage root — so a crafted key cannot read or write
  outside the brain's storage area.

- **Tool output is sanitized at the boundary.** Free-text fields returned by MCP tools (which may have
  originated in a poisoned document) are run through `sanitize_text`
  (`backend/stoa/mcp/sanitize.py`) — stripping invisible/format characters, defanging markdown/HTML
  auto-fetch vectors, and neutralizing ANSI/control sequences — so a *client* consuming stoa's output
  can't be turned into the exfiltration leg (defense-in-depth behind the closed-world no-fetch design).

**Residual risk (honest).**

- **`auto_write` is a loaded footgun by consent.** If an owner enables auto-write on a brain, MCP
  writes bypass the human review gate and land directly — the poisoning surface of Threat 1 reopens for
  that brain. This is deliberate (some workflows want it) but it is a real tradeoff the operator owns.
- **A write-scoped token is trusted within its scope.** Authorization confirms *that* the caller may
  write to *this* brain; it does not judge the *content* being written. A legitimately write-authorized
  but compromised agent can still poison the graph — the review gate (when on) is the containment.

---

## Threat 3 — Answer-time exfiltration / citation integrity

**The threat.** Three answer-time attacks:

- **Cross-brain leak.** A capability scoped to one brain coaxes stoa into reading or enumerating a
  *different* brain — leaking content across a boundary the caller was never granted.
- **Citation spoofing.** An answer cites sources that don't exist, or attaches a link that points
  somewhere other than the real source — fake provenance that makes a fabricated answer look grounded.
- **Deep-link abuse.** A source's "open this passage" link is built from attacker-influenced text and
  is turned into a redirect/exfiltration URL.

**Mitigations stoa ships.**

- **Brain-scope confinement on EVERY read surface (verified).** A single greppable invariant confines a
  brain-scoped token's visible-brain set to exactly its one brain — intersecting the visible set with
  the token's scope, so a scoped token can never enumerate or read a sibling brain, and an out-of-scope
  extra brain is dropped rather than leaked:
  - The invariant: `backend/stoa/auth/tokens.py` `confine_to_token_scope(...)` (~lines 117-125) —
    `return visible & {scope}` when the token carries a brain scope, unconfined otherwise.
  - Applied on all read/enumeration surfaces:
    - `backend/stoa/api/routes/chat.py` — the `/ask` + `/ask/stream` brain resolver (~line 102).
    - `backend/stoa/api/routes/brains.py` — GET brains listing (~line 94).
    - `backend/stoa/mcp/brains.py` — `resolve_brain(...)` (~line 47).
    - `backend/stoa/mcp/tools.py` — the brain-listing tool (~line 37).
  - Failure mode is fail-closed: a scoped token asking about another owned brain 404s exactly like the
    write path, so read and write agree.

- **Citations are built from TRUSTED internal ids, not model output.** Provenance is assembled by
  resolving each citation's chunk id to its real `(source_id, ordinal)` *from the database* and keying
  the sources by that — not by trusting free-text the model produced:
  `backend/stoa/retrieval/provenance.py` `resolve_source_by_chunk(...)` (~line 22) and
  `build_sources(...)` / `build_sources_from_map(...)` (~lines 48/72). Malformed refs are skipped;
  a lookup failure degrades to *no* sources (logged), never a fabricated one — provenance fails open to
  "fewer sources," never to a broken or invented citation.

- **Deep-link URLs are built from UUIDs only, with a defense-in-depth validator.** A source's
  `stoa_url` is constructed from trusted internal UUIDs against the configured public origin; a
  non-UUID (a title, claim text) can never reach the URL path, and the built URL is validated:
  `backend/stoa/mcp/deeplink.py` `_coerce_uuid(...)` (~line 85, raises `UnsafeSourceUrl` on any
  non-UUID) and `build_source_url(...)` (~line 97) behind `assert_internal_https_url(...)` (rejects
  userinfo/credentials, off-origin hosts, and non-https/non-loopback schemes). A construction failure
  omits *that one* link and logs it — the citation is kept, the answer is not blocked
  (`build_sources` `_attach_urls`, ~line 106).

- **Honest coverage signals instead of false confidence.** When an answer rests on conflicting or
  superseded claims, or on a single source, stoa says so rather than presenting thin evidence as solid:
  `backend/stoa/retrieval/provenance.py` `gap_note_for(...)` (~line 122). It is deliberately
  conservative (only high-confidence signals) because a wrong trust signal erodes trust more than none.

**Residual risk (honest).**

- Confinement guarantees a *scoped* token can't cross brains, and authorization guarantees a caller
  only sees brains granted to them — but an operator who *shares* a brain with a collaborator has, by
  definition, chosen to let that collaborator read it. Sharing is a consent decision, not a bug.
- Citation *integrity* (the link points at a real source) is enforced structurally; citation
  *sufficiency* (is this the right source, is the claim true) is a judgment stoa surfaces via coverage
  signals but does not adjudicate. An answer can be faithfully grounded in a poisoned claim — Threat 1's
  review gate, not answer-time controls, is where that is meant to be caught.

---

## Provider credentials and infrastructure (cross-cutting)

stoa calls the LLM/embedding provider on the operator's own keys. Beyond the closed-world no-fetch tool
surface (Threat 1) and the network-can't-read-server-disk gate (Threat 2), the one place stoa probes an
operator-supplied URL — the local-model (Ollama) reachability check — is guarded against
instance-metadata exfiltration and does not follow redirects:
`backend/stoa/providers/validate.py` (`_ssrf_guard(...)` blocks the link-local / instance-metadata
range; `_probe_ollama(...)` uses `follow_redirects=False`). Credentials are never logged; user-supplied
strings written to the brain timeline are stripped of control characters first
(`backend/stoa/log_safety.py` `_safe_log_summary(...)`) so a log line can't be spoofed.

## Summary

| Threat | Primary mitigation | Backstop | Residual risk |
|---|---|---|---|
| Ingestion prompt injection / graph poisoning | Data-delimited, schema-constrained extraction; closed-world no-fetch | Human review gate (default) | Auto-commit bypasses the gate; data-poisoning needs human judgment |
| MCP write surface | `authorize_brain` (scope + role, fail-closed); server-side write posture | `auto_write` defaults off → review; path-traversal + no-server-disk gates | A write-authorized-but-compromised agent within scope |
| Answer-time exfiltration / citation integrity | Brain-scope confinement on every read; UUID-only, DB-resolved citations + validated deep-links | Honest coverage/conflict signals | Sharing is consented access; citation *sufficiency* is judgment, not enforced |

stoa's security posture is defense-in-depth and honest-by-default: untrusted input is treated as data,
writes are authorized and default to a human review gate, reads are confined to what the caller was
granted, and provenance is built from trusted ids — with the residual risks named plainly above rather
than papered over.
