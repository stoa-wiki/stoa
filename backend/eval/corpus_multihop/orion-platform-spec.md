# Orion Platform — Technical Specification

> Service spec for the Orion real-time recommendations platform. This document is the authoritative
> reference for Orion's identity, data layer, error codes, endpoints, limits, dependencies, SLAs, and
> the on-call runbook. Where it disagrees with older planning notes, this spec wins.

## Service identity

- **Service name:** Orion
- **Function:** customer-facing real-time recommendations platform.
- **Error code prefix:** `ORI-4xx`. All client-and-session-facing Orion errors are namespaced under
  the `ORI-4xx` family. The two you will see most often:
  - `ORI-401` — **stale recommendation state**: the serving layer read a recommendation record whose
    derived scores were older than the freshness ceiling, so Orion declined to serve it and triggered
    a recompute rather than return a stale recommendation.
  - `ORI-409` — **session-write conflict**: two concurrent updates to the same session record
    collided on the system of record, so Orion rejected the later write and asked the caller to retry
    against the current version.

## Data layer

Orion uses **Aurora** as its primary datastore and system of record. All primary entity records —
customers, sessions, and recommendation state — are persisted in Aurora. The recommendation compute
layer reads from Aurora and writes derived scores back to it. The Orion entity tables are owned by
the Orion team; no other service writes directly to the Orion Aurora cluster.

When Orion's hosting region moves, the Aurora cluster moves with it: the data layer is co-located
with compute in a single region, because a real-time recommendations workload cannot tolerate a
cross-region read on the serving path.

## Hosting region

Orion is hosted in the **Helsinki** region. The deployment manifests target Helsinki for both the
compute layer and the regional Aurora cluster. (Helsinki superseded an earlier Dublin plan; see the
quarterly planning transcript for the decision and its driver.)

## Endpoints

- `POST /v1/recommend` — returns a ranked recommendation set for a session.
- `POST /v1/feedback` — records an interaction event that updates recommendation state.
- `GET /v1/health` — liveness probe.

## Rate limits

Recommendation requests are capped per tenant. Exceeding the cap does **not** queue — Orion fast-fails
with an `ORI-401`-adjacent backpressure signal and sheds the excess, because a delayed recommendation
is worth less than a fresh one. Tenants are expected to client-side throttle to the published cap.

## Dependencies

- **Aurora** (system of record — single-writer, owned by the Orion team).
- **the external analytics vendor's** analytics event stream (reporting/dashboard layer only; **not**
  on the recommendation-serving path — an analytics-feed outage degrades dashboards, not
  recommendations).

## SLAs

- Serving-path availability target: 99.95% monthly.
- Recommendation freshness ceiling: derived scores no older than the published freshness window;
  breaching it raises `ORI-401` and forces a recompute.
- Reporting-layer (analytics-fed dashboards) freshness is **best-effort**, not covered by the serving
  SLA.

## On-call runbook

- **Primary on-call (serving incidents):** Wei Lam. Carries the pager for anything touching the
  recommendation-serving path.
- **Escalation / owner:** the Orion project owner.
- Reporting-tier issues (including the external analytics feed) are a **no-page daytime queue**, never
  a 3am page-out.
- `ORI-409` session-write conflicts that spike beyond the error budget escalate to Wei Lam; sustained
  `ORI-401` recompute storms indicate an Aurora read-latency problem and escalate to the Aurora
  on-call as a co-investigation.

## Serving-path architecture

The recommendation-serving path is the latency-critical hot path and is documented here in detail
because most Orion incidents originate in it. A `POST /v1/recommend` request flows through four
stages: (1) session resolution, where the caller's session token is resolved to a session record
read from Aurora; (2) candidate generation, where the recommendation compute layer produces a
candidate set; (3) scoring, where derived scores are read from Aurora and ranked; and (4) freshness
gating, where any candidate whose derived score is older than the freshness ceiling is dropped and a
recompute is triggered, surfacing `ORI-401` if too few fresh candidates remain. The dominant latency
cost historically lived in stages 1 and 3, which each round-tripped Aurora separately. The read-path
projection work (tracked separately) collapses those into a single pre-joined read; until it lands,
treat repeated Aurora round-trips as the first thing to check when serving latency regresses.

The feedback path (`POST /v1/feedback`) is asynchronous relative to serving: an interaction event is
journaled to Aurora and updates recommendation state out of band, so a slow feedback write never
blocks a recommend response. A `ORI-409` session-write conflict is raised when two feedback events
for the same session collide; the caller is expected to retry against the current session version.

## Capacity and scaling

Orion scales the compute layer horizontally; the Aurora cluster is the scaling bottleneck under
write-heavy feedback bursts. The published per-tenant cap exists to keep any one tenant from
saturating Aurora write capacity. There is no queue in front of the serving path by design — a
delayed recommendation is worth materially less than a fresh one, so excess load is shed rather than
queued, and tenants are expected to honor the cap with client-side throttling. Read replicas absorb
the recommend-path reads; the primary handles feedback writes.

## Versioning and compatibility

The Orion API is versioned in the path (`/v1/...`). The recommendation response schema is additive-
only within a major version: new fields may be added, existing fields are never removed or
repurposed within `v1`. A breaking change to the response shape would ship as `/v2/recommend`
alongside `/v1` during a deprecation window. The `ORI-4xx` error code family is stable across minor
versions; new codes may be added but existing codes never change meaning.

## Migration notes

The Helsinki cutover (superseding the Dublin plan) moved both the compute layer and the Aurora
cluster together — there is no supported configuration in which Orion's compute is in one region and
its Aurora system of record is in another, because the serving path cannot tolerate a cross-region
read. During the cutover, the external analytics reporting feed was re-pointed independently and on its
own schedule, since it is reporting-tier and off the serving path; the feed cutover therefore did not
gate the regional go-live.
