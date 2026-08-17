# Vega Platform — Technical Specification

> Service spec for the Vega notifications platform. Authoritative reference for Vega's identity, data
> layer, status codes, endpoints, limits, dependencies, SLAs, and on-call runbook.

## Service identity

- **Service name:** Vega
- **Function:** notifications platform — it accepts a notification request from any internal service,
  selects the delivery channel (push / email / SMS), delivers it, and tracks the delivery outcome.
- **Status code family:** `VEG-2xx`. Vega reports notification outcomes as `VEG-2xx` status codes.
  The two you will see most often:
  - `VEG-204` — **delivered, no receipt**: the notification was accepted by the channel but the
    recipient device returned no read receipt within the tracking window.
  - `VEG-201` — **queued for retry**: the channel was momentarily unavailable, so Vega has queued the
    notification for a later delivery attempt.

## Data layer

Vega uses **CockroachDB** as its primary datastore and system of record. The notification and
delivery-outcome tables are owned by the Vega team; no other service writes directly to the Vega
CockroachDB cluster. Every notification's lifecycle — queued, delivered, receipt-confirmed, or
retry-exhausted — is journaled to CockroachDB so the outcome (`VEG-201` / `VEG-204` / delivered) is
reconstructable after the fact.

## Hosting region

Vega is hosted in the **Sydney** region. The deployment manifests target Sydney for both the compute
layer and the regional CockroachDB cluster. Vega is single-region this quarter; multi-region is
deferred — the notification workload lacks the data-residency pressure that the fraud-scoring side
carries.

## Endpoints

- `POST /v1/notify` — enqueues a notification for delivery.
- `GET /v1/notify/{id}` — fetches the delivery outcome (`VEG-201` / `VEG-204` / delivered).
- `GET /v1/health` — liveness probe.

## Rate limits

Notification requests are capped per channel. Exceeding the cap defers delivery and returns a
`VEG-201` (queued for retry) to the caller, rather than dropping the notification — a missed
notification is treated as worse than a delayed one.

## Dependencies

- **CockroachDB** (system of record — single-writer, owned by the Vega team).
- **the external delivery-health telemetry vendor's** delivery-health metrics stream — supplies
  per-channel success rates, latency percentiles, and receipt rates to the **reporting layer only**.
  The telemetry feed is reporting-tier: it is **not** on the delivery path, and it must **not** be read
  for hot-path control decisions (e.g. the per-channel circuit breaker trips off Vega's own local
  failure counts, never off the telemetry feed).

## SLAs

- Delivery-acceptance target: a notify request is accepted and either delivered or queued (`VEG-201`)
  within the published window.
- Receipt confirmation (`VEG-204` resolution) is **best-effort** — Vega cannot guarantee a recipient
  device returns a read receipt, so receipt rate is a reporting metric, not an SLA.

## On-call runbook

- **Named escalation contact (delivery incidents):** Rosalind Achterberg. She is the page-out for any
  incident where notifications are not going out (channel down, retry queue backing up, breaker
  tripped), and the one who decides whether to fail over channels or accept the degradation.
- Reporting-tier issues — a telemetry-feed gap, a stale dashboard — are a **no-page daytime queue**,
  never a page-out.
- A spike in `VEG-204` (delivered, no receipt) is a *tracking-quality* signal, not a delivery outage —
  investigate the receipt path, do not page on it.

## The delivery-and-tracking loop

The core of Vega is a deliver-then-track loop, documented here because the `VEG-2xx` codes map onto
its stages. A `POST /v1/notify` proceeds through: (1) channel selection, where Vega picks push, email,
or SMS based on the recipient's reachability and the notification's class; (2) delivery attempt, where
Vega hands the notification to the chosen channel — a momentarily-unavailable channel queues the
notification and returns `VEG-201` (queued for retry); (3) acceptance, where a channel that accepts the
notification moves it to the tracking stage; and (4) receipt tracking, where Vega waits for the
recipient device to return a read receipt inside the tracking window — if none arrives, the outcome is
`VEG-204` (delivered, no receipt). Every stage transition is journaled to CockroachDB, so the final
outcome is always reconstructable.

The crucial semantic distinction the platform enforces everywhere: `VEG-201` is a *channel* outcome
(the channel wasn't available, so we queued), while `VEG-204` is a *recipient* outcome (the channel
worked fine, but the recipient never confirmed reading). They look superficially similar — both are
"not fully delivered" — but they have opposite root causes and opposite remediations, and conflating
them is the single most common Vega operational mistake.

## The per-channel circuit breaker

Under a *sustained* channel outage, the naive retry behavior (keep returning `VEG-201` after a
per-attempt timeout) backs up the retry queue. The per-channel circuit breaker fast-fails to `VEG-201`
on an open circuit without touching the dead channel, and probes periodically to reset. By design the
breaker trips off Vega's **own local in-process failure counts only** — never off the reporting-tier
telemetry feed — because reading a reporting-tier feed to make a hot-path control decision would let
a dashboard outage disrupt live delivery. The breaker is blind to `VEG-204`: a missing receipt is not
a channel failure and must not trip it.

## Capacity and scaling

Vega scales the delivery workers horizontally; the CockroachDB cluster is sized for the journal write
rate, which is one-write-per-lifecycle-transition per notification. The per-channel rate cap defers
delivery (`VEG-201`) rather than dropping, because a missed notification is treated as worse than a
delayed one. There is no global queue ceiling that drops notifications; backpressure is expressed as
`VEG-201` deferral.

## Versioning and compatibility

The Vega API is path-versioned (`/v1/...`). The notify request and outcome schemas are additive-only
within `v1`. The `VEG-2xx` status family is stable: `VEG-201` and `VEG-204` never change meaning, and
new codes are only added. The set of supported channels can grow without an API version bump, since
channel selection is internal.

## Migration notes

Vega stayed deliberately single-region in Sydney this quarter — the notification workload lacks the
data-residency pressure that the fraud-scoring side carries, so multi-region was deferred to next
year. There is therefore no region-migration runbook for Vega yet; when multi-region is taken up, the
CockroachDB cluster's geo-distribution will be the central design question, since the lifecycle
journal is the system of record.
