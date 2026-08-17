# stoa on AWS — the CDK deploy (lite & production)

One-command AWS deployments of stoa, as infrastructure-as-code. **Two tiers**, selected by
`-c tier=lite|production`:

- **Lite** — one small box (EC2 + RDS + Caddy auto-HTTPS), ~$32/mo. Best for one person who wants their
  brain hosted lightly. [Jump to Lite ↓](#lite-tier--c-tierlite)
- **Production** (the default) — ECS Fargate + Aurora Serverless v2 + ALB, ~$115/mo. Best for a shared /
  multi-user instance you want to grow.

Prefer a non-AWS host? stoa is a standard Docker app — the provider-agnostic compose+Caddy recipe in
[`../lite/`](../lite/) runs the same image on any VPS, and [`../../render.yaml`](../../render.yaml) is a
one-click PaaS path. The full itemized costs + the honest caveats live in
[`../README.md`](../README.md) (the deploy guide). This file is the AWS CDK reference.

---

## Production tier (`-c tier=production`, the default)

Deploys stoa as ECS Fargate (one task) backed by Aurora Serverless v2 (pgvector) and S3. Same image as
`docker compose up` — only the environment differs. **Two access modes:**

- **Single-user (default):** internet-facing ALB whose security group admits **only your IP**. HTTP
  only, no login. The IP is the sole access control — don't share the URL.
- **Multi-user auth mode (`-c auth=true`):** **HTTPS via CloudFront** in front of the ALB (free
  `*.cloudfront.net` cert — no domain needed), a **Cognito OIDC login**, and an ALB reachable **only
  through your CloudFront**. Two locks, defense in depth: the SG admits only the AWS-managed CloudFront
  origin-facing prefix list (CloudFront edges, not one IP / not the open internet) **and** the ALB
  listener forwards only when it sees your secret `X-Origin-Verify` header (which only your CloudFront
  injects) — everything else gets a 403. This closes the classic CloudFront→ALB origin bypass (the
  shared prefix list otherwise lets *any* attacker's CloudFront reach the ALB). Your users reach it via
  the HTTPS CloudFront URL and log in; **auth, not an IP allowlist, is the access control**, so
  `allowedIp` isn't required in this mode.

Multi-user brain sharing rides on the auth mode. A real custom domain drops in later with no code
change — see "Bring your own domain" below.

## Prerequisites
- AWS credentials for the target account (`aws sts get-caller-identity` works).
- `uv` installed; Docker running (CDK builds the image locally).
- CDK CLI matching `aws-cdk-lib` (this repo pins a recent lib). If `cdk deploy` reports a cloud-assembly
  schema mismatch, upgrade: `npm install -g aws-cdk@latest`.

## Deploy
```bash
cd deploy/aws
# Single-user (IP-locked HTTP):
./deploy.sh                       # auto-detects your public IP, builds arm64 by default
ALLOWED_IP=203.0.113.7/32 ARCH=amd64 ./deploy.sh   # or pin explicitly

# Multi-user auth mode (HTTPS + Cognito login, reachable by your users via CloudFront):
AUTH=true ./deploy.sh
ORIGIN_SECRET=<pin-a-stable-hex-string> AUTH=true ./deploy.sh   # pin so re-deploys don't rotate it
```
`deploy.sh` generates a random `X-Origin-Verify` origin secret if `ORIGIN_SECRET` is unset — fine for a
one-off, but **pin it** (`ORIGIN_SECRET=…`) for a stable instance so a re-deploy doesn't rotate the
header and needlessly update CloudFront + the ALB rule. Single-user: the `AlbUrl` output is your instance
URL. Auth mode: the **`AppUrl`** output (the HTTPS CloudFront URL) is what you share with your users —
open it and log in via Cognito.

### First login (auth mode)
Cognito is **invite-only** (`AllowAdminCreateUserOnly`). After deploy, create users in the User Pool
(`UserPoolId` output) — AWS console → Cognito → Users → *Create user*, or `aws cognito-idp
admin-create-user`. The **first** identity to log in becomes the owner (app-side bootstrap); invite your
users and grant them brains from the UI. The `HostedLoginUrl` output is the Cognito Hosted UI entry point.

### Bring your own domain (no code change)
CloudFront serves on its `*.cloudfront.net` domain by default. To use a real domain, pass both a FQDN and
an **ACM cert in us-east-1** (CloudFront's cert region):
```bash
cdk deploy StoaStack -c auth=true \
  -c domain=stoa.example.com \
  -c certArn=arn:aws:acm:us-east-1:<acct>:certificate/<id>
```
The distribution attaches the domain + cert, and the OIDC redirect/callback URLs switch to it
automatically. Point a DNS CNAME/alias at the `CloudFrontDomain` output.

## Update your allowed IP (single-user mode, when your network changes)
Re-run `./deploy.sh` from the new network (it re-detects your IP), or `ALLOWED_IP=<new>/32 ./deploy.sh`.
One flag, no source edits. (Not needed in auth mode.)

## Outputs
- `AlbUrl` — the raw ALB URL (single-user mode entry point; in auth mode the ALB is CloudFront-only).
- `AppUrl` — **(auth mode)** the HTTPS CloudFront URL to share with your users. **Share this one.**
- `CloudFrontDomain` — **(auth mode)** the `*.cloudfront.net` domain (DNS target for a custom domain).
- `UserPoolId` / `HostedLoginUrl` — **(auth mode)** Cognito pool + Hosted UI login URL.
- `BucketName` — the S3 bucket holding brain bundles.
- `DbEndpoint` / `DbSecretArn` — Aurora connection (injected into the task automatically).

## Cost
Production ≈ **$115–121/mo** idle (up to ~$250 under sustained load); Lite ≈ **$32/mo**. Full itemized
breakdown + the "why" + how it was verified are in [`../README.md`](../README.md). **Leave a deployment
up only while you need it; `./destroy.sh` when done** — an idle Production stack bills ~$4/day.

## Tear down
```bash
./destroy.sh
```
Aurora is deleted with a final **snapshot**; the S3 bucket is **retained** (both by design, so an
accidental destroy never loses data). Delete the snapshot + bucket manually if you want them gone.

## Lite tier (`-c tier=lite`)

A cheap single-box shape for one person who wants their brain hosted lightly (~$32/mo). It's its **own
stack** (`StoaLiteStack`) — deploying it never touches the production `StoaStack`.

```bash
cd deploy/aws
# No domain → the box uses <elastic-ip>.sslip.io (a REAL Let's-Encrypt cert, zero DNS setup):
uv run cdk deploy StoaLiteStack -c tier=lite
# Bring your own domain (point its A-record at the ElasticIp output FIRST, then deploy):
uv run cdk deploy StoaLiteStack -c tier=lite -c domain=stoa.example.com
# Tear down (RDS final snapshot; the S3 brain bundle is RETAINED — your brain survives):
uv run cdk destroy StoaLiteStack -c tier=lite
```

> **Re-deploying after a failed/rolled-back first deploy:** the S3 bundle bucket is deterministically
> named + **RETAIN**, so it survives a rollback. A subsequent `cdk deploy` then fails with *"bucket …
> already exists"*. That's the RETAIN policy protecting your brain working as intended. If the failed
> deploy never ingested anything (the bucket is empty), just delete it (`aws s3 rb
> s3://stoa-lite-<account>-<region>`) and re-deploy; if it holds a brain, keep it — a healthy re-deploy
> reattaches it automatically.

**What it provisions:** ONE **EC2 `t4g.small`** (2 GB, Graviton) in a **public subnet** with an
**Elastic IP**, running the same image via Docker + **Caddy** (automatic Let's-Encrypt HTTPS on :443 —
no ALB); a managed **RDS `db.t4g.micro`** (Postgres 16 + pgvector, private/isolated, single-AZ,
encrypted, 7-day backups); the brain bundle in a **deterministically-named, versioned, RETAIN** S3
bucket (`stoa-lite-{account}-{region}` → a box rebuild reattaches it); **no ALB, no NAT** (the box
egresses to Bedrock through the free Internet Gateway). Least-privilege instance role (Bedrock
invoke-only, S3 get/put/delete, DB-secret read); managed **keylessly via SSM Session Manager**
(`aws ssm start-session --target <InstanceId output>`) — **no SSH, no key pair**, only :80+:443 open.
**Inference is remote/BYO on lite** (the box does not run local models). Outputs: `AppUrl`, `ElasticIp`,
`BucketName`, `DbEndpoint`, `InstanceId`.

The **same recipe runs provider-agnostically** on any Docker VM — [`../lite/`](../lite/)
(`docker-compose.yml` + `Caddyfile`) — and via a one-click PaaS ([`../../render.yaml`](../../render.yaml)).
Boot/HTTPS is proven by [`../../scripts/smoke/deploy_lite_smoke.sh`](../../scripts/smoke/deploy_lite_smoke.sh).

## What's provisioned (production)
3-tier VPC (public / private-with-egress / isolated) + 1 NAT + S3 gateway endpoint · Aurora Serverless
v2 (PG16.11, pgvector) in isolated subnets, **storage-encrypted, 7-day backups** · S3 (versioned,
retained, BlockPublicAccess all) · ECS Fargate service (desired count 1) in private subnets ·
internet-facing ALB · IAM task role (S3 R/W + DB-secret read + Bedrock scoped to the two model ARNs) +
execution role (ECR + Logs).

**Auth mode (`-c auth=true`) adds:** a CloudFront distribution (HTTPS, `CachingDisabled` +
`AllViewerExceptHostHeader` so the dynamic auth app's cookies/headers/query pass through, HTTP-only to
the ALB origin, injecting a secret `X-Origin-Verify` request header) · a Cognito user pool + app client
(OIDC authorization-code flow, invite-only, **min-12 password policy + optional TOTP MFA**) · the client
secret plumbed into the container as a real ECS secret via a Secrets Manager secret populated at deploy
time (CDK's `DescribeCognitoUserPoolClient` custom resource resolves the value — no plaintext in the
template) · a 64-char session-signing secret · ALB ingress scoped to the CloudFront origin-facing managed
prefix list (CloudFront-only, not one IP, not `0.0.0.0/0`) **and** an ALB listener that 403s by default
and forwards only on the matching `X-Origin-Verify` header — so only your CloudFront gets through, not
any attacker's distribution pointed at the ALB DNS (the origin-bypass fix). The origin-verify value is a
plain string in the template by CloudFront necessity (it can't resolve a Secrets Manager ref in an origin
header); accepted, since it only grants ALB reachability — the data stays gated behind the Cognito
session + CSRF/Origin checks.

## Security posture & accepted cfn-guard findings
The synthesized template passes **cfn-lint (0 errors)**. **cfn-guard** (default AWS-security baseline)
reports findings that fall into three buckets for this **single-user, short-lived validation** instance:

- **Fixed in code:** Aurora at-rest encryption, 7-day automated backups, auto minor-version upgrades, and
  Bedrock IAM scoped to the specific model/inference-profile ARNs (no `Resource: "*"`).
- **False positives (config already correct):** the RDS master-password rules (the password is a Secrets
  Manager `{{resolve:...}}` dynamic reference — the secure pattern), S3 public-ACL (the bucket sets
  `BlockPublicAccess` all), and the public-subnet auto-assign-IP rule (only the public ALB tier assigns
  IPs by design; the task and DB are private/isolated).
- **Consciously accepted for this cut** (documented trade-offs, revisit for a larger production instance):
  S3 Object Lock & access logging & cross-region replication; RDS Multi-AZ, enhanced monitoring, log
  exports, and **deletion protection** (intentionally off so `destroy.sh` works — the cluster's `SNAPSHOT`
  removal policy still prevents silent data loss); default all-egress security-group rules (required for
  the task to reach Bedrock/ECR/Secrets/Logs via the NAT — ingress is the locked boundary, and the DB
  sits in isolated subnets with no egress route).

The **auth mode**: CloudFront serves HTTPS (the browser leg is TLS; the CF→ALB origin leg is HTTP inside
AWS by design), the ALB is CloudFront-only — *and* only-your-CloudFront via the `X-Origin-Verify` header
(tighter than the /32 lock; closes the shared-prefix-list origin bypass) — and the Cognito client secret
is stored as a Secrets Manager `{{resolve}}`-style GetAtt reference (never plaintext). One
**consciously-accepted** auth-mode item: the `X-Origin-Verify` value is a plain string in the template
because CloudFront can't resolve a Secrets Manager ref in an origin custom header. Accepted — it's a
shared origin secret (not a user credential); the only thing it grants is passing the ALB listener rule
(HTTP reachability), and the data stays gated behind the Cognito session + CSRF/Origin checks, so its
blast radius is exactly the origin-SG hardening it restores. The 3 baseline findings above are the same
in both modes.

**Access boundary by mode:** single-user = IP-locked HTTP ALB; auth = HTTPS CloudFront + Cognito login,
ALB reachable only via CloudFront. A custom domain (ACM cert in us-east-1) drops in with
`-c domain`/`-c certArn`, no code change.

> **Note on HA:** the production stack deploys a **single-AZ Aurora Serverless v2 writer** (no standby
> reader) — the VPC spans two AZs and Fargate auto-heals, but the DB itself is not multi-AZ HA as
> shipped. Add a reader instance for genuine DB HA. See [`../README.md`](../README.md) for details.
