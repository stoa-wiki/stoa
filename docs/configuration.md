# Configuration

**You probably only need 2-3 variables.** `docker compose up` already gives you a database and
storage — the one thing you have to choose is an **LLM provider** (stoa needs a model to read your
documents and answer questions). Everything else has a sensible default.

stoa reads its configuration from environment variables (or a `.env` file — copy
[`.env.example`](../.env.example)). **Every variable is prefixed `STOA_`.** They fall into three tiers:

| Tier | What it covers | Do you need it? |
|---|---|---|
| **[Tier 1](#tier-1--minimum-to-stand-up)** | Just boot — database + storage | Handled for you by `docker compose up` |
| **[Tier 2](#tier-2--pick-one-provider)** | Make it work — pick **one** LLM provider | **Yes — this is the choice you make** |
| **[Tier 3](#tier-3--advanced-optional-tuning)** | Advanced tuning — retrieval, ingestion, auth, rate-limits, model overrides | No — optional, reference only |

---

## Tier 1 — minimum to stand up

Running `docker compose up` sets these for you. You only touch them if you run the app **without**
compose (e.g. against your own Postgres).

| Variable | Default | What it is |
|---|---|---|
| `STOA_DATABASE_URL` | `postgresql+psycopg://stoa:stoa@localhost:5432/stoa` | The Postgres connection. Compose points it at the bundled database automatically. |
| `STOA_STORAGE_PROVIDER` | `filesystem` | Where brains live. `filesystem` = on disk (local default). `s3` needs `STOA_S3_BUCKET` + AWS credentials. |
| `STOA_STORAGE_FS_ROOT` | `./_stoa_storage` | Disk path for the `filesystem` provider. |

That is the whole of Tier 1. With `docker compose up` you never set any of it by hand.

---

## Tier 2 — pick ONE provider

stoa needs a model to extract a graph from your documents and to answer questions. Choose **one** of
the blocks below and set only the variables it lists. `STOA_LLM_PROVIDER` selects the provider. Under
`docker compose up` it defaults to `bedrock`; running the app **without** compose defaults to `fake`
(the test-only provider), so you must set a real provider yourself.

> The `fake` provider exists only for the test suite — it cannot read a real document. Always pick a
> real provider below.

### (a) Amazon Bedrock via your AWS profile — the default (recommended)

The zero-key path: no key to paste. stoa uses your existing `~/.aws` credentials (docker-compose
mounts them into the container), and AWS resolves them the normal way — `AWS_PROFILE`, environment keys,
or an instance/task role.

| Variable | Value |
|---|---|
| `STOA_LLM_PROVIDER` | `bedrock` |
| `STOA_AWS_REGION` | `us-west-2` |
| `STOA_BEDROCK_MODEL_ID` | `us.anthropic.claude-opus-4-8` |

```bash
STOA_LLM_PROVIDER=bedrock
STOA_AWS_REGION=us-west-2
STOA_BEDROCK_MODEL_ID=us.anthropic.claude-opus-4-8
# AWS_PROFILE=default    # only if you use a non-default profile
```

> **Why `us-west-2` and the `us.` prefix?** The default model is served through a **cross-region
> inference profile**, whose id carries a regional prefix (`us.`) and is enabled in `us-west-2`. The
> bare id (`anthropic.claude-opus-4-8`) or a different region is rejected by Bedrock with a validation /
> model-not-found error. Keep both as shown unless you have set up a profile in another region (then use
> `eu.` / `apac.` to match).

### (b) Amazon Bedrock via a Bedrock API key (bearer token)

Same as (a) but authenticates with a Bedrock bearer token instead of an AWS profile. Use this when you
don't have an AWS credential chain available.

| Variable | Value |
|---|---|
| `STOA_LLM_PROVIDER` | `bedrock` |
| `STOA_AWS_REGION` | `us-west-2` |
| `STOA_BEDROCK_API_KEY` | your Bedrock bearer token |

```bash
STOA_LLM_PROVIDER=bedrock
STOA_AWS_REGION=us-west-2
STOA_BEDROCK_API_KEY=your-bedrock-bearer-token
```

### (c) OpenAI

Bring your own OpenAI key. OpenAI provides both chat and embedding models, so nothing else is needed.

| Variable | Value |
|---|---|
| `STOA_LLM_PROVIDER` | `openai` |
| `STOA_OPENAI_API_KEY` | `sk-...` |

```bash
STOA_LLM_PROVIDER=openai
STOA_OPENAI_API_KEY=sk-...
```

### (d) Anthropic — READ THIS: you must also configure an embedder

Anthropic gives you excellent chat and extraction models, but **Anthropic has no embeddings API.**
stoa needs embeddings for search, so if you pick Anthropic **you must point stoa at a separate
embedder or it will refuse to start** (a clear config error at boot, not a silent failure).

> With the optional `stoa[embedder-local]` extra installed, a bundled local embedder activates
> automatically and no embedder config is needed — the default Docker image ships without extras, so
> the two options below apply there.

You have two ways to supply the embedder:

| Variable | Value | Notes |
|---|---|---|
| `STOA_LLM_PROVIDER` | `anthropic` | |
| `STOA_ANTHROPIC_API_KEY` | `sk-ant-...` | your Anthropic key |
| **either** `STOA_AWS_REGION` | `us-west-2` | embeddings via Amazon Bedrock Titan (needs AWS creds) |
| **or** `STOA_MODEL_EMBED` | `ollama/bge-m3` | embeddings via a local Ollama model (or any other embedder) |

```bash
# Anthropic for chat + a Bedrock Titan embedder:
STOA_LLM_PROVIDER=anthropic
STOA_ANTHROPIC_API_KEY=sk-ant-...
STOA_AWS_REGION=us-west-2

# — OR — Anthropic for chat + a local Ollama embedder:
STOA_LLM_PROVIDER=anthropic
STOA_ANTHROPIC_API_KEY=sk-ant-...
STOA_MODEL_EMBED=ollama/bge-m3
```

### (e) Fully local via Ollama — no key, nothing leaves your machine

Run everything on your own hardware. Requires [Ollama](https://ollama.com) running (`ollama serve`)
with the models pulled. stoa's local defaults are `bge-m3` (embeddings), `qwen3:8b` (fast tasks), and
`qwen3:32b` (extraction/chat) — pull what you'll use, e.g. `ollama pull bge-m3`.

| Variable | Value | Notes |
|---|---|---|
| `STOA_LLM_PROVIDER` | `ollama` | |
| `STOA_OLLAMA_BASE_URL` | *(leave unset)* | Optional. Unset resolves automatically: `http://host.docker.internal:11434` when stoa runs in Docker (so `docker compose up` reaches the `ollama serve` on your host), `http://localhost:11434` on bare metal. Set it only to point at a *different* Ollama (a remote GPU box, a tunnel, a custom port) — an explicit value always wins. |

With `docker compose up` you only need `STOA_LLM_PROVIDER=ollama` — stoa reaches the host's Ollama at
`host.docker.internal:11434` on its own (the compose file maps that alias so it resolves on Linux too,
and Docker Desktop provides it on macOS/Windows). Set `STOA_OLLAMA_BASE_URL` only to override:

```bash
STOA_LLM_PROVIDER=ollama
# Nothing else needed for a host `ollama serve`. Override only to point elsewhere:
# STOA_OLLAMA_BASE_URL=http://gpu-box:11434
```

### (f) Google (Gemini)

Bring your own Google AI Studio (Gemini) key. Google provides both chat and embedding models, so
nothing else is needed.

| Variable | Value |
|---|---|
| `STOA_LLM_PROVIDER` | `google` |
| `STOA_GOOGLE_API_KEY` | your Google AI Studio API key |

```bash
STOA_LLM_PROVIDER=google
STOA_GOOGLE_API_KEY=...
```

The Gemini defaults use Google's rolling `-latest` aliases so they track its current models:
`gemini-flash-lite-latest` (fast tasks), `gemini-pro-latest` (extraction / chat), and
`gemini-embedding-001` (embeddings). Override any of them with the `STOA_MODEL_*` variables below.

### Verify your provider works

After setting a provider, you can confirm the credentials and model are actually reachable **before**
relying on it — see the [provider validation script](../scripts/README.md). One command prints a
PASS/SKIP/FAIL line per provider.

---

## Tier 3 — advanced (optional tuning)

**None of these are needed to get started.** They are grouped reference for operators who want to tune
retrieval, harden auth, or override models. Every value below has a working default; leave a group
alone unless you specifically need to change it.

<details>
<summary><strong>Per-task &amp; per-provider model overrides</strong></summary>

Override the model used for a specific pipeline stage (litellm `provider/model` strings). Unset =
the selected provider's default for that stage.

| Variable | Default | What it overrides |
|---|---|---|
| `STOA_MODEL_EMBED` | provider default | The embedding model (also the escape hatch for Anthropic — see Tier 2d). |
| `STOA_MODEL_DESCRIBE` | provider default | The fast one-line document summary. |
| `STOA_MODEL_EXTRACT` | provider default | Graph extraction (strong reasoner). |
| `STOA_MODEL_RECONCILE` | provider default | Merging new claims against the graph. |
| `STOA_MODEL_CHAT` | provider default | Answering questions. |
| `STOA_MODEL_RERANKER` | unset (off) | Cross-encoder reranker model, or `local/<name>` for the bundled backend. |
| `STOA_BEDROCK_MODEL_ID` | `us.anthropic.claude-opus-4-8` | The Bedrock strong-tier model (chat/extract/reconcile). |
| `STOA_BEDROCK_EMBEDDING_MODEL_ID` | `amazon.titan-embed-text-v2:0` | The Bedrock embedding model. |
</details>

<details>
<summary><strong>Retrieval tuning</strong></summary>

All always-on-by-default, strictly-better mechanics with sensible defaults; these exist for A/B and as
operator escape hatches. Changing them does not require re-ingesting your documents (they act at query
time), except the chunking group below.

| Variable | Default | What it does |
|---|---|---|
| `STOA_RETRIEVAL_HYBRID` | `true` | Semantic + keyword fusion (better recall). |
| `STOA_RETRIEVAL_CANDIDATE_K` | `50` | Wide per-signal pool retrieved before fusion. |
| `STOA_RETRIEVAL_SEED_K` | `8` | Nearest chunks used as graph entry points. |
| `STOA_RETRIEVAL_GRAPH_DEPTH` | `1` | Edge-hops walked out from the seed nodes. |
| `STOA_RETRIEVAL_PPR` | `true` | Personalized-PageRank graph traversal (adaptive, additive). |
| `STOA_PPR_DAMPING` | `0.5` | PPR edge-follow probability (rest restarts at the query). |
| `STOA_PPR_PROMOTE_K` | `3` | Max bridge chunks PPR may add to the cited set. |
| `STOA_PPR_MAX_NODES` | `4000` | Above this, PPR runs on a bounded subgraph (scale guard). |
| `STOA_RETRIEVAL_GATE` | `true` | Cheap per-query decision about which expensive steps fire. |
| `STOA_GATE_AGREEMENT_TOPK` | `3` | Per-arm top hits the agreement signal compares. |
| `STOA_GATE_AGREEMENT_MIN` | `2` | Overlap at/above which retrieval is deemed confident. |
| `STOA_GRAPH_VIZ_MAX_NODES` | `300` | Full-graph render cap for the brain graph view. |
| `STOA_GRAPH_VIZ_MAX_EDGES` | `2000` | Edge payload cap for the graph view. |
</details>

<details>
<summary><strong>Chunking &amp; context sizing</strong></summary>

Sized in tokens. **Changing the `chunk_*` values re-chunks and re-embeds** future documents, so it
affects ingestion, not just retrieval.

| Variable | Default | What it does |
|---|---|---|
| `STOA_CHUNK_TARGET_TOKENS` | `512` | Target chunk size. |
| `STOA_CHUNK_OVERLAP_TOKENS` | `64` | Overlap between adjacent chunks. |
| `STOA_CONTEXT_BUDGET_TOKENS` | `8000` | Retrieval context budget per answer. |
| `STOA_CONTEXTUAL_RETRIEVAL` | `true` | Per-chunk LLM situating blurb (disable to cut cost). |
| `STOA_CONTENT_AWARE_EXTRACTION` | `false` | Genre-inference hint fed into extraction. |
</details>

<details>
<summary><strong>Entity resolution</strong></summary>

Vector-similarity merge suggestions in review mode. Distances are cosine distance in `[0, 2]` (smaller
= more similar).

| Variable | Default | What it does |
|---|---|---|
| `STOA_RESOLUTION_CANDIDATE_K` | `5` | Nearest existing nodes considered as merge candidates. |
| `STOA_RESOLUTION_SUGGEST_DISTANCE` | `0.25` | Show as a merge candidate at/below this distance. |
| `STOA_RESOLUTION_AUTOACCEPT_DISTANCE` | `0.10` | Pre-select "will merge" at/below this distance. |
</details>

<details>
<summary><strong>Ingestion resilience &amp; behavior</strong></summary>

Graceful failure + retry. Defaults match the AWS SDK "standard" retry profile.

| Variable | Default | What it does |
|---|---|---|
| `STOA_INGEST_MAX_ATTEMPTS` | `3` | Total attempts (1 initial + 2 retries). |
| `STOA_INGEST_RETRY_BACKOFF_BASE` | `1.0` | Backoff base (seconds). |
| `STOA_INGEST_RETRY_BACKOFF_CAP` | `20.0` | Backoff cap (seconds). |
| `STOA_INGEST_JOB_HEARTBEAT_INTERVAL` | `30.0` | How often a running worker pings. |
| `STOA_INGEST_JOB_STALE_AFTER` | `120.0` | Heartbeat age after which a job is orphaned. |
| `STOA_INGEST_RECOVERY_SWEEP_INTERVAL` | `60.0` | Orphan-sweep cadence. |
| `STOA_INGEST_DESCRIBE_MAX_CHARS` | `4000` | Markdown prefix fed to the one-line summarizer. |
| `STOA_EXTRACT_REPAIR_ATTEMPTS` | `2` | Re-asks for valid JSON after a parse slip (0 disables). |
</details>

<details>
<summary><strong>Storage, converter &amp; hosting</strong></summary>

| Variable | Default | What it does |
|---|---|---|
| `STOA_S3_BUCKET` | (empty) | Bucket name when `STOA_STORAGE_PROVIDER=s3`. |
| `STOA_DOCUMENT_CONVERTER` | `markitdown` | Raw-bytes-to-markdown converter. |
| `STOA_STATIC_DIR` | unset | Path to the built web UI to serve from the API (set in the Docker image). |
| `STOA_HOSTING_EDITION` | `self-hosted` | The honest "where your data lives" badge: `local`, `self-hosted`, or `managed`. Explicit, never auto-detected. `docker compose up` sets `local`. |
| `STOA_NAV_LINKS` | (empty) | Optional operator-configured extra top-bar navigation links, as a JSON array of `{label, href}` objects, e.g. `[{"label":"Docs","href":"https://docs.example.com"}]`. Explicit, never auto-detected. Empty renders no extra links (byte-identical top bar). |
</details>

<details>
<summary><strong>Authentication &amp; identity</strong></summary>

stoa defaults to the **zero-friction no-auth path** (`none`): every request is the implicit owner —
perfect for local single-user use. Set `STOA_AUTH_MODE` only when you expose stoa to others. stoa never
stores a credential itself. See the [deploy docs](../deploy/) for full auth setup.

| Variable | Default | What it does |
|---|---|---|
| `STOA_AUTH_MODE` | `none` | `none` (no login), `proxy` (trust a gateway header), or `oidc` (delegate login). |
| `STOA_AUTH_OWNER_EMAILS` | (empty) | Verified emails allowed to claim the owner/admin role. Empty = first verified login becomes owner. **Set this for any open-signup deployment.** |
| `STOA_AUTH_SESSION_SECRET` | (empty) | Signs session ids — **required** when `auth_mode != none`. |
| `STOA_AUTH_SESSION_IDLE_SECONDS` | `28800` | Idle session timeout (8h). |
| `STOA_AUTH_SESSION_ABSOLUTE_SECONDS` | `604800` | Absolute session lifetime (7d). |
| `STOA_AUTH_PUBLIC_ORIGIN` | (empty) | Public `scheme://host` when behind a TLS-terminating proxy/CDN (for the CSRF Origin check). |

**Proxy mode** (`auth_mode=proxy`) — trust an identity header from a gateway, guarded so a spoofed
header can't impersonate. At least one provenance guard is mandatory or the app refuses to boot.

| Variable | Default | What it does |
|---|---|---|
| `STOA_AUTH_PROXY_HEADER` | (empty) | The identity header to read (e.g. `X-Auth-Request-Email`). Required in proxy mode. |
| `STOA_AUTH_TRUSTED_PROXY_IPS` | (empty) | Comma-separated IPs/CIDRs the peer must match. |
| `STOA_AUTH_SHARED_SECRET` | (empty) | A secret header value the proxy injects. |
| `STOA_AUTH_SHARED_SECRET_HEADER` | `X-Stoa-Proxy-Secret` | Header the proxy injects the shared secret into. |
| `STOA_AUTH_ALLOW_UNTRUSTED_PROXY` | `false` | Explicit override to accept any peer (documented risk). |
| `STOA_AUTH_JWT_JWKS_URL` | (empty) | Verify a signed proxy JWT (strongest; e.g. Cloudflare Access). |
| `STOA_AUTH_JWT_AUDIENCE` | (empty) | Expected JWT audience. |
| `STOA_AUTH_JWT_ISSUER` | (empty) | Expected JWT issuer. |
| `STOA_AUTH_JWT_HEADER` | `Cf-Access-Jwt-Assertion` | Header carrying the signed assertion. |

**OIDC mode** (`auth_mode=oidc`) — delegate login to an OIDC provider.

| Variable | Default | What it does |
|---|---|---|
| `STOA_AUTH_OIDC_ISSUER` | (empty) | The OIDC issuer URL. |
| `STOA_AUTH_OIDC_CLIENT_ID` | (empty) | OIDC client id. |
| `STOA_AUTH_OIDC_CLIENT_SECRET` | (empty) | OIDC client secret. |
| `STOA_AUTH_OIDC_REDIRECT_URL` | (empty) | Redirect URL registered with the IdP. |
| `STOA_AUTH_OIDC_LOGOUT_URL` | (empty) | IdP logout endpoint (for RP-initiated logout). |
| `STOA_AUTH_OIDC_PROVIDERS` | (empty) | Comma-separated OIDC provider slugs for multi-provider login. |
| `STOA_AUTH_GROUPS_MAX_AGE_SECONDS` | (unset) | Freshness window (seconds) for cached identity-provider group memberships used in group-based brain sharing. Unset tracks the session lifetime. |
</details>

<details>
<summary><strong>OAuth 2.1 authorization server (for MCP client self-onboarding)</strong></summary>

Opt-in, off by default. When enabled (and `auth_mode != none`, served over HTTPS) stoa runs its own
OAuth authorization server so MCP clients can self-register.

| Variable | Default | What it does |
|---|---|---|
| `STOA_OAUTH_AS_ENABLED` | `false` | Enable the built-in OAuth authorization server. |
| `STOA_OAUTH_DCR_OPEN` | `true` | Allow open dynamic client registration. |
| `STOA_OAUTH_ACCESS_TOKEN_TTL` | `3600` | Access-token lifetime (seconds). |
| `STOA_OAUTH_CODE_TTL` | `300` | Authorization-code lifetime (seconds). |
</details>

<details>
<summary><strong>MCP transport</strong></summary>

| Variable | Default | What it does |
|---|---|---|
| `STOA_MCP_ALLOWED_HOSTS` | (empty) | Host allowlist for the mounted `/mcp` endpoint (DNS-rebinding guard). Empty = localhost-only. Set to your public host + internal host when behind a proxy/CDN; a bare `*` allows any host. |
| `STOA_MCP_MAX_FILE_MB` | `25` | Max size of a file the local stdio ingest tool reads off disk. |
</details>

<details>
<summary><strong>Rate limiting (auth/OAuth endpoints)</strong></summary>

Per-IP token buckets protecting against brute-force / DoS. Generous defaults; `capacity` = burst size,
`refill_per_min` = sustained rate.

| Variable | Default | What it does |
|---|---|---|
| `STOA_RATELIMIT_ENABLED` | `true` | Master switch. |
| `STOA_RATELIMIT_REGISTER_CAPACITY` | `20` | Burst for client registration. |
| `STOA_RATELIMIT_REGISTER_REFILL_PER_MIN` | `20.0` | Sustained rate for registration. |
| `STOA_RATELIMIT_TOKEN_CAPACITY` | `120` | Burst for token issuance. |
| `STOA_RATELIMIT_TOKEN_REFILL_PER_MIN` | `120.0` | Sustained rate for token issuance. |
| `STOA_RATELIMIT_AUTHORIZE_CAPACITY` | `60` | Burst for authorize. |
| `STOA_RATELIMIT_AUTHORIZE_REFILL_PER_MIN` | `60.0` | Sustained rate for authorize. |
| `STOA_RATELIMIT_LOGIN_CAPACITY` | `30` | Burst for login. |
| `STOA_RATELIMIT_LOGIN_REFILL_PER_MIN` | `30.0` | Sustained rate for login. |
| `STOA_RATELIMIT_RETRY_AFTER_SECONDS` | `60` | `Retry-After` value when limited. |
</details>

---

## See also

- [`.env.example`](../.env.example) — copy-paste starting point.
- [Provider validation script](../scripts/README.md) — confirm a provider actually works.
- [Connect guides](connect/) — wire stoa up to Claude, ChatGPT, Claude Code, and other MCP clients.
- [Deploy guides](../deploy/) — self-host on one box or production infra.
