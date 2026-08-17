# scripts/

Operational scripts for stoa. Run them from the repo (each finds the backend `uv` environment on
its own where it needs it).

## `validate_providers.py` — provider validation script

Proves that every LLM provider stoa claims to support **actually works** in your environment. For
each provider it can reach, it:

1. **Construct check (always, no network):** asserts the provider builds cleanly — the same eager
   build stoa's startup does, so a boot-crash misconfig is caught here first.
2. **Live probe (only when credentials are present):** a tiny real chat + embedding call (or a
   reachability probe for Ollama).

It prints a **PASS / SKIP / FAIL** line per provider and exits non-zero **only** on a real FAIL (a
provider that is configured but doesn't work). A provider with no credentials is a clean **SKIP**,
not a failure — the output prints the exact command to validate it once you have the key.

### Run it

```bash
# Validates whatever this environment can reach (fake always; Bedrock if AWS creds resolve; etc.):
python oss/scripts/validate_providers.py
```

The script re-execs itself under the backend `uv` environment automatically, so a bare `python`
invocation from the repo root works.

### What needs credentials

| Provider | Validated when… | Command to validate it |
|---|---|---|
| `fake` | always (test stub, no network) | — |
| `bedrock` | an AWS credential chain resolves (uses the `default` profile when `AWS_PROFILE` is unset), or `STOA_BEDROCK_API_KEY` is set | `AWS_PROFILE=default STOA_AWS_REGION=us-west-2 python oss/scripts/validate_providers.py` |
| `openai` | `STOA_OPENAI_API_KEY` is set | `STOA_OPENAI_API_KEY=sk-... python oss/scripts/validate_providers.py` |
| `anthropic` | `STOA_ANTHROPIC_API_KEY` is set **and** an embedder is configured (`STOA_AWS_REGION` for Bedrock Titan, or `STOA_MODEL_EMBED`) — Anthropic has no embeddings API | `STOA_ANTHROPIC_API_KEY=sk-ant-... STOA_AWS_REGION=us-west-2 python oss/scripts/validate_providers.py` |
| `ollama` | `STOA_OLLAMA_BASE_URL` is set or `localhost:11434` is reachable | `STOA_OLLAMA_BASE_URL=http://localhost:11434 python oss/scripts/validate_providers.py` |

You can validate several at once by exporting multiple credentials in the same invocation.

### Optional end-to-end (real ingest + ask)

Set `RUN_PROVIDER_E2E=1` to additionally run a tiny real `ingest` + `ask` of a fixture document for
each **configured** provider, asserting a non-empty, cited answer. This needs a reachable Postgres
(`STOA_DATABASE_URL`) with migrations applied:

```bash
RUN_PROVIDER_E2E=1 python oss/scripts/validate_providers.py
```

See [`docs/configuration.md`](../docs/configuration.md) for the full provider setup reference.

## `smoke/` — end-to-end smoke tests

Shell scripts that drive real running surfaces (MCP transport, OAuth DCR, deploy). Each is gated
behind `RUN_SMOKE=1` and documents what it proves in its header.

## Development helpers

- **`dev.sh`** — bring up the full local stack for development: starts Postgres, applies migrations,
  runs the backend on `:8000` and the Vite frontend on `:5173`, then opens a browser. `-f` / `--frontend`
  runs the frontend only; `NO_OPEN=1` skips opening the browser.
- **`reset.sh`** — reset local dev state. `--servers` stops the dev processes; `--data` drops the local
  Postgres volume and storage; no flag does both. **Local dev only — it deletes local data.**
- **`gen-connect.sh`** — regenerate the connect docs + skill: exports the live MCP surface manifest from
  the backend, then runs `npm run gen:connect`. Run it after changing the MCP tools or the connect
  registry/templates (a doc-freshness test fails if the committed output drifts).
