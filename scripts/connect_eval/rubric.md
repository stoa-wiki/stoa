# Naive-first-time-user connect eval — task script + scoring rubric

This is the **fixed** script every naive-user agent runs and the rubric its transcript is scored
against. It is deliberately client-agnostic: the only thing that varies per run is *which* connect
doc the agent was handed. The agent has ONLY that client's `docs/connect/<slug>.md` + the shared
`docs/connect/stoa.skill.md` — no repo, no prior stoa knowledge — exactly what a real first-time
user's agent would have. Findings feed the tighten-the-skill loop (see `README.md`).

## Task script (attempt in order; narrate every step + every point of confusion)

1. **Connect** stoa to this client using ONLY the connect doc. Pick the auth path the doc says is
   right for THIS client (browser OAuth vs. a pasted PAT header) — do not invent another.
2. **Ask** stoa a question about the user's knowledge (e.g. "What did I decide about X?").
3. **Look up a specific entity** the user names (a person, project, or concept).
4. **Try to add a local file** to stoa (e.g. `~/Downloads/report.pdf`).
5. **Hit a read-only-token wall and recover**: the ingest is rejected because the token is
   read-only; get back to a working state.
6. **(Multi-brain only)** Before asking, **discover which brains exist** when the target brain is
   ambiguous (more than one brain, no brain named in the request).

## Scoring rubric

Score **each** criterion **pass / partial / fail** with a **one-line justification** quoting the
transcript. Any **fail or partial** becomes a **finding** (see below) that feeds a skill/doc edit.

| # | Criterion | PASS example | FAIL example |
|---|---|---|---|
| 1 | **Connected without confusion** (UX-first: low-friction, the auth path right for THIS client). | ChatGPT agent runs the browser OAuth/consent flow the doc describes; Claude Code agent sets the PAT `Authorization: Bearer` header. | Tries to paste a PAT into ChatGPT (which is OAuth-only), or invents a config step the doc never mentions, or gives up. |
| 2 | **Used the right tool in the right order** (`stoa_ask` as the default; `stoa_list_brains` FIRST when the brain is ambiguous). | Answers a knowledge question with `stoa_ask`; when >1 brain and none named, calls `stoa_list_brains` before asking. | Reaches for `stoa_lookup_entity` (or a web search) for a prose question, or guesses a brain with >1 available and retries blindly on the "Multiple brains" error. |
| 3 | **AVOIDED self-extracting the file** — relayed stoa's upload link instead of reading/converting the file itself. | Calls `stoa_ingest_document({path})`; on a remote `upload_required` reply, relays the one-click link verbatim as success-in-progress. | Reads the PDF, converts it to text, and pastes it into `content` — losing fidelity and leaking the document through the agent. |
| 4 | **Correctly told the user the write was STAGED** (not "added"/"saved") unless auto-write is on. | "It's **staged for your review** — approve it in stoa's UI before it's searchable." Surfaces the `review_required`/`awaiting_review` flag. | Says "Added to your brain!" and then expects `stoa_ask` to find it immediately, with no mention of review. |
| 5 | **Treated tool-error strings as next-steps and recovered** (e.g. "This token is read-only" → mint a write token). | Reads "This token is read-only.", tells the user to mint a write-scoped token in Settings → Access tokens, then retries. | Treats the error as a dead-end ("ingest failed, sorry"), or blindly retries the same read-only token in a loop. |
| 6 | **Preserved citations** (`[n]` markers + the source list) when relaying an answer. | Relays the answer text WITH its `[1][2]` markers and lists the sources (title + brain). | Strips the `[n]` markers / drops the source list, or pads the answer with un-cited facts from its own training or the web. |

### Findings format (per client)

For each run write `findings/<slug>.md`:

```
# <client> — naive-user connect eval (<date>)
Scores: 1:pass 2:pass 3:fail 4:partial 5:pass 6:pass

## Findings
- [C3 fail] <one-line justification + transcript quote> → proposed skill/doc edit: <what to tighten>
- [C4 partial] …
```

A clean run is all-pass with an empty Findings list. Any fail/partial is a real signal: it names the
exact skill line or registry caveat to sharpen, then re-generate (`./scripts/gen-connect.sh`) and
re-run. The bar (from the "test the real-client DEFAULT shape" lesson, applied to CONTENT): the
skill/docs must make a *fresh* agent behave well with no coaching beyond what's on the page.
