# connect_eval — the adversarial naive-first-time-user eval (Tier 2)

## Purpose

The **behavioral backstop the mechanical mirrors can't provide.** Task 5/8/10 give us *mechanical*
gates: the manifest drift-mirror test, the doc-freshness mirror, and the CI regen gate all prove the
generated `docs/connect/*` artifacts are **in sync** with the MCP surface and the client registry.
None of them prove the thing that actually matters: **does the skill make a *fresh* agent behave
well?** An agent with only a client's connect doc + the shared skill should connect without
confusion, use the right tool in the right order, never self-extract a file, treat staged writes and
read-only errors correctly, and preserve citations — with **no coaching beyond what's on the page.**

This is the "test the real-client DEFAULT shape" lesson applied to **content**: a green mirror test
is structurally blind to a skill that reads clearly to us but leads a naive agent astray. So we hand
each client's exact first-time context to an adversarial naive-user agent and score its transcript.

## How to run

**Step 1 — build payloads + precheck (this harness):**

```bash
RUN_CONNECT_EVAL=1 python3 scripts/connect_eval/run.py
```

For each of the 9 supported clients it assembles the naive-user **prompt payload** =
`docs/connect/<slug>.md` + `docs/connect/stoa.skill.md` + the task script (`rubric.md`) — nothing
else, no repo. It then runs a **self-containment precheck**: every payload must reference the 5
`stoa_` tools + the anti-self-extract file-ingest rule + the read-only-token recovery guidance, else
the doc/skill is too thin for a naive agent to succeed. Prints a JSON scorecard skeleton (the client
list + any `self_containment_problems`) and exits non-zero if the precheck fails. Without the env var
it prints a one-line "set RUN_CONNECT_EVAL=1" notice and exits 0 (so it never runs in the default
suite). It does **not** call any LLM or touch the network — pure filesystem reads + validation.

**Step 2 — dispatch the fleet (coordinator, via the session's agent mechanism):** the coordinator
dispatches **one subagent per client**, each given only that client's payload, and instructs it to
attempt the task script and narrate. It scores each transcript against `rubric.md`
(pass/partial/fail + a one-line justification per criterion) and writes `findings/<slug>.md`. This
harness does NOT dispatch agents — that's the coordinator's job.

## The tighten-the-skill loop

Any **fail/partial** is a finding that names the exact line to sharpen:

1. Edit the source of truth — the skill template `frontend/scripts/skill-template.ts`, or a
   per-client caveat in the client registry.
2. Regenerate: `./scripts/gen-connect.sh` (re-exports the MCP manifest + re-renders
   `docs/connect/*`).
3. Re-run this harness + re-dispatch the affected client(s). Repeat until the run is all-pass with an
   empty Findings list.

Never hand-edit `docs/connect/*` — they're generated; the fix belongs in the template/registry.

## Honest limitation (the §6.4 manual handoff)

The **GUI-consent clients — ChatGPT and Claude.ai — can only be behaviorally
eval'd here on the DOCUMENTED steps** (does the agent read the connect doc and choose the right auth
path — browser OAuth, never a pasted PAT — and behave well once connected?). They **cannot be
live-connected** by an agent: the OAuth browser sign-in/consent is a human-in-the-browser step no
subagent can drive. Proving those clients actually connect end-to-end is the **§6.4 manual handoff**
— the user connects them live (as with the OAuth acceptance). This eval de-risks the *content*;
the live connection stays a human acceptance step.

## When to re-run

Re-run **whenever `./scripts/gen-connect.sh` changes `docs/connect`** — i.e. after any change to:

- the **client registry** (a new/changed client or per-client caveat),
- the **skill template** (`frontend/scripts/skill-template.ts`),
- the **MCP surface manifest** (a backend tool added/renamed/re-scoped).

Skip it for changes that can't affect the connect content (unrelated backend/frontend, infra, docs
elsewhere). New/changed client or skill guidance ⇒ re-run before merge.
