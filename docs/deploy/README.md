# Self-host stoa — deploy guide & honest cost breakdown

stoa is **local-first and free**. The fastest path is `docker compose up` on a machine you already
have — **$0 in hosting**, you only pay your model provider (and nothing at all if you run local models
via Ollama). This guide covers that, plus two optional **AWS reference deployments** for when you want
stoa reachable beyond your own machine — with **real, itemized costs we measured on live AWS**, not
estimates.

> **These cloud deployments are AWS-only reference configs (for now).** They're two opinionated,
> known-good shapes — not the only way. stoa is a standard Docker app; any VPS, container host, or
> cloud that runs `docker compose` works, and often costs less. We publish the AWS numbers because they
> are the ones we can measure end-to-end and stand behind.

---

## The three ways to run stoa

| Flavor | What it is | Reach | Hosting cost¹ | Best for |
|---|---|---|---|---|
| **Local** | `docker compose up` on your machine | localhost | **$0** | Trying stoa; personal daily use |
| **Lite** (`-c tier=lite`) | One small cloud box + auto-HTTPS (Caddy) | A URL you can hit from anywhere | **~$32/mo** on-demand AWS (≈ $20–25 with a 1-yr commit); **$5–20/mo** on a generic VPS | A personal always-on instance |
| **Production** (`-c tier=production`) | Fargate + Aurora + load balancer | A scalable, managed-services deployment | **~$115–125/mo idle**, up to ~$250 under sustained load | A shared/team instance you want to grow |

¹ **Hosting only — excludes model/token cost.** What you pay your LLM provider (or $0 fully-local) is
separate; see [Model providers & cost](#model-providers--cost). All AWS figures are **on-demand,
us-west-2, always-on (730 h/mo)**, measured 2026-07-23 against the AWS Price List API.

```
  Local (docker compose)        Lite (one box)              Production (managed services)
  ┌───────────────────┐         ┌───────────────────┐       ┌──────────────────────────────┐
  │ your machine       │        │ 1× small VM        │       │  Load balancer                │
  │  stoa + Postgres   │        │  Caddy (auto-TLS)  │       │    │                          │
  │  localhost:8000    │        │  stoa + Postgres   │       │  Fargate task (stoa)          │
  │  $0 hosting        │        │  a public URL      │       │  Aurora Serverless v2 (DB)    │
  └───────────────────┘         └───────────────────┘       │  NAT · S3 (your brain files)  │
                                                             └──────────────────────────────┘
        cheapest ───────────────────────────────────────────────────────► most scalable
```

---

## Local — `docker compose up` (start here)

```bash
git clone <repo> && cd stoa
cp .env.example .env          # then set ONE model provider — see Configuration
docker compose up
# → open http://localhost:8000, drop in a document, ask a question
```

- **Hosting cost: $0.** Runs entirely on your machine; your brain is a folder of files you own.
- You only need a **model provider** (Bedrock / OpenAI / Anthropic / Ollama). Fully local with Ollama =
  **$0 total**. See **[configuration.md](../configuration.md)** — you typically need only 2–3 env vars.
- This is the whole product. The cloud flavors below just make it *reachable from elsewhere*; they add
  no features.

---

## One-click on Render (no server to manage)

The lowest-friction hosted path if you don't want to run a VPS. The repo ships a
[`render.yaml`](../../render.yaml) blueprint: create a Blueprint from the repo on
[Render](https://render.com), and it builds the image, provisions a managed Postgres (with pgvector),
and serves the app over automatic HTTPS on a `*.onrender.com` URL. After it deploys, set your model
provider's key in the Render dashboard (the blueprint marks those secrets `sync: false`, so they're
never committed). Roughly the Lite tier's cost, with near-zero ops.

---

## Lite

One small always-on box (~$32/mo on-demand AWS). A single VM running stoa + Postgres behind **Caddy**,
which fetches a real Let's-Encrypt certificate automatically (validated live: HTTPS with **zero DNS
setup** via a `<ip>.sslip.io` hostname). No load balancer, no NAT, which is what keeps it cheap.

```bash
cd deploy/aws
uv sync                                         # install the CDK app's dependencies
uv run cdk bootstrap                            # once per AWS account + region
uv run cdk deploy StoaLiteStack -c tier=lite    # outputs the box's HTTPS URL; open it, set a provider, ask
```

Exact commands, options, and teardown are in the [AWS CDK reference](../../deploy/aws/).

**Itemized cost (measured, on-demand us-west-2, 730 h/mo):**

| Resource | What / why | Monthly |
|---|---|---|
| EC2 `t4g.small` (1) | The box. Graviton/ARM burstable — cheapest shape for an API-bound app | $12.26 |
| Public IPv4 (1) | AWS bills every public IPv4 since Feb 2024 (~$3.65/mo each) | $3.65 |
| EBS gp3 root (30 GB) | Disk | $2.40 |
| RDS `db.t4g.micro` PostgreSQL (single-AZ) | The index DB | $11.68 |
| RDS storage (20 GB gp2) | | $2.30 |
| S3 (your brain, ~1 GB) | Serialized brain bundle | $0.02 |
| NAT / load balancer | **none by design** — egress via the free internet gateway; TLS on-box via Caddy | $0 |
| **Total** | | **≈ $32/mo** |

> **AWS on-demand vs. a generic VPS.** On a plain VPS (Hetzner / DigitalOcean / etc.) running the same
> `docker compose`, the box is the only cost — **$5–20/mo**. On **AWS on-demand**, managed RDS + the
> public IPv4 charge bring it to ~$32; a 1-year Savings Plan / Reserved Instance on the EC2 + RDS lands
> around $20–25. The ~$32 figure is the honest on-demand number, not a best-case one.

**Deploy flavor for `deploy/lite/`** (compose + Caddy, for a VPS you already have) lives in
[`../../deploy/lite/`](../../deploy/lite/).

---

## Production

Fargate + Aurora (~$115–125/mo idle). A containerized deployment behind an Application Load Balancer,
with the database on **Aurora Serverless v2** (scales with load) and your brain files in S3. Validated
end-to-end live: deploys from zero in ~10 min, with frontend + backend + real-Bedrock ingest→ask→cited-answer
all working.

```bash
cd deploy/aws
./deploy.sh                 # single-user, IP-locked HTTP (production is the default tier)
AUTH=true ./deploy.sh       # multi-user: HTTPS via CloudFront + Cognito login + remote MCP (see notes)
```

`deploy.sh` runs `uv sync`, bootstraps, and deploys; `AUTH=true` also generates the CloudFront origin
secret for you. Full options (custom domain, pinning the secret, teardown) are in the
[AWS CDK reference](../../deploy/aws/).

**Itemized cost (measured, on-demand us-west-2, always-on, idle):**

| Resource | What / why | Monthly |
|---|---|---|
| Fargate (0.5 vCPU + 1 GB, ARM) | The stoa container | $14.42 |
| NAT Gateway | Private-subnet egress (hourly, before data) | $32.85 |
| Application Load Balancer | HTTPS entry + health checks (+ ~$0–6 LCU) | $16.43 |
| Aurora Serverless v2 @ 0.5 ACU floor | The DB, idle floor ($0.12/ACU-hr) | $43.80 |
| Aurora storage (~5 GB) | | $0.50 |
| Public IPv4 (ALB ENIs, 2 AZ) | | $7.30 |
| S3 (your brain, ~1 GB) | | $0.02 |
| **Total (idle)** | | **≈ $115–121/mo** |
| **Under sustained load** (Aurora at 2 ACU) | +$0.12/ACU-hr × 1.5 × 730 | **up to ~$250/mo** |

Auth mode adds CloudFront + Cognito — ~$0 at low scale (free tiers). NAT data-transfer and CloudFront
egress are usage-driven and excluded above.

> **Where the money goes.** The **fixed floor** — NAT ~$33 + Aurora ~$44 + ALB ~$16 + public IPv4 ~$7 —
> is most of the bill, and it's there whether or not you send a single query. That's exactly why **Lite
> exists**: if you don't need managed scale, you skip the NAT + ALB + Aurora floor entirely.

### ⚠️ Two honest notes on Production

- **The database is NOT highly-available as shipped.** `-c tier=production` deploys a **single-AZ Aurora
  Serverless v2 writer** (no standby reader). The VPC spans two availability zones and the app container
  auto-heals, but if the writer's AZ fails, the DB is down until Aurora restarts it. For genuine DB HA,
  add a reader instance (~+$44/mo at 0.5 ACU). We call this out rather than imply "HA" you don't have.
- **Remote MCP requires auth mode.** The `/mcp` endpoint is served to remote clients **only when you
  deploy with `-c auth=true`** (which sets the MCP host allowlist for the load-balancer/CDN hostname).
  In Lite or single-user Production without auth, `/mcp` returns **421 Invalid Host header** to remote
  callers by design (a DNS-rebinding guard). Local stdio MCP works everywhere; **remote HTTP MCP = auth
  mode.** (You can also set `STOA_MCP_ALLOWED_HOSTS` yourself — see [configuration.md](../configuration.md).)

---

## Turn on login safely over HTTPS

stoa can gate access behind your identity provider over **OpenID Connect (OIDC)** — it delegates login
and never stores a credential. **Only enable it once the instance has real HTTPS**, never over plain
HTTP (a login cookie sent in the clear is a login stolen in the clear).

- **AWS Production (`AUTH=true`):** login is set up for you (CloudFront HTTPS + a Cognito user pool).
  Nothing to configure here.
- **Lite / VPS (Caddy) or Render:** you already have HTTPS, so it's safe to turn on stoa's own OIDC
  login. Point it at any OIDC provider (Google, Okta, Entra, Auth0, Keycloak, …) and set, in `.env`:

  ```bash
  STOA_AUTH_MODE=oidc
  STOA_AUTH_PUBLIC_ORIGIN=https://your-domain        # your public HTTPS URL
  STOA_AUTH_SESSION_SECRET=<a 64-char random string>
  STOA_AUTH_OIDC_ISSUER=https://your-idp/…           # from your provider
  STOA_AUTH_OIDC_CLIENT_ID=…
  STOA_AUTH_OIDC_CLIENT_SECRET=…
  STOA_AUTH_OIDC_REDIRECT_URL=https://your-domain/…  # the callback your provider expects
  ```

The **first identity to log in becomes the owner**; invite others and grant them brains from the UI.
The full variable list (multi-provider, owner bootstrap, logout) is in
[configuration.md](../configuration.md).

## Custom domains (and the Cloudflare gotcha)

- **Lite / VPS (Caddy):** point your domain's A-record at the box's public IP and set `DOMAIN` in
  `.env`; Caddy fetches and renews a real Let's-Encrypt certificate automatically.
- **Cloudflare users:** if the record is proxied ("orange cloud"), Cloudflare intercepts port 80 and
  the Let's-Encrypt HTTP-01 challenge fails. Use "grey cloud" (DNS-only) for that record, or switch
  Caddy to a DNS-01 challenge (a custom build with the Cloudflare DNS plugin).
- **AWS:** bring your own domain by passing `-c domain=…` plus an ACM certificate in `us-east-1` — see
  the [AWS CDK reference](../../deploy/aws/).

---

## Model providers & cost

Hosting cost above is **infrastructure only**. Your model spend is separate and fully under your control:

- **Fully local (Ollama): $0.** No API calls leave your box. Needs ~8 GB+ RAM for a useful model.
- **Cloud (Bedrock / OpenAI / Anthropic):** you pay that provider per token, on **your own key** — stoa
  never proxies or marks it up. A personal knowledge base is light usage; ingestion is the main cost
  (embeddings + one extraction pass per document), queries are cheap.
- Pick and configure a provider in **[configuration.md](../configuration.md)** (Tier 2 — one provider,
  2–3 env vars). Note: an Anthropic-only setup also needs a separate embedding provider (Anthropic has
  no embeddings API) — the config guide explains the options.

---

## Back up your brain

Your brain is **a folder of files you own** — that folder *is* your backup. Copy it, sync it, or
version it like any other directory. The database is a **rebuildable index**: if you lose it, re-import
the serialized brain bundle (cheap, lossless, no LLM re-extraction). You are never locked in.

---

## How we verified this — *not* an estimate

Most "cost of self-hosting" pages are calculator guesses. **These numbers are measured.** We actually
did this, and you can reproduce every step:

1. **Deployed both flavors on real AWS** (`cdk deploy -c tier=lite` and `-c tier=production`,
   us-west-2), from zero.
2. **Ran the real product on them** — ingested a document and got a cited answer back through real
   Amazon Bedrock (not a mock), confirming each stack actually serves stoa's frontend + backend + query
   loop end-to-end.
3. **Read the cost off the resources AWS actually provisioned** — then priced every line against the
   **AWS Price List Query API** (the same source that feeds your real bill), not a guess.
4. **Tore it all down.** (Which is why these are one-command deploys — spin up, measure, destroy.)

**Verify each unit price yourself** (public, no account needed) — e.g. the Aurora ACU-hour rate:

```bash
aws pricing get-products --region us-east-1 --service-code AmazonRDS \
  --filters 'Type=TERM_MATCH,Field=productFamily,Value=Serverless V2' \
            'Type=TERM_MATCH,Field=regionCode,Value=us-west-2' \
  --query 'PriceList' --output text | head
# → $0.12 / ACU-hr  (× 0.5 ACU floor × 730 h = $43.80/mo, the Aurora line above)
```

The same `get-products` query reproduces every other line (Fargate vCPU/GB-hr, NAT hourly, ALB hourly,
public IPv4, EC2, RDS, EBS, S3) — swap the `service-code` + `productFamily`. Full SKU list per line is
in the tables above.

### Rebuild it in the AWS Pricing Calculator

Prefer the visual [AWS Pricing Calculator](https://calculator.aws)? It has **no shareable-link API**, so
rather than a link that could silently go stale, here's the exact recipe to reproduce our Production
number in ~5 minutes (region **US West (Oregon) / us-west-2** for all):

| Add this service | Configure |
|---|---|
| **AWS Fargate** | Linux/ARM, 1 task, 0.5 vCPU, 1 GB, 730 h/mo |
| **Amazon Aurora PostgreSQL** | Serverless v2, 0.5 ACU minimum, 730 h/mo, ~5 GB storage |
| **NAT Gateway** | 1 gateway, 730 h/mo (data transfer = your usage) |
| **Application Load Balancer** | 1 ALB, 730 h/mo, ~1 LCU |
| **Public IPv4** | 2 addresses (ALB ENIs), 730 h/mo |
| **Amazon S3** | Standard, ~1 GB |

That lands at **~$115–120/mo**, matching our measured figure. (Lite: swap Fargate+Aurora+NAT+ALB for
**1× EC2 `t4g.small`** + **1× RDS `db.t4g.micro`** + **1 public IPv4** + 30 GB EBS → ~$32/mo.)

> **Prices drift** — re-check before relying on them; these were current 2026-07-23, us-west-2,
> on-demand. And remember: **leave a real deployment up only while validating, then tear it down**
> (`./destroy.sh` / `cdk destroy`) — an idle Production stack bills ~$4/day whether you use it or not.
