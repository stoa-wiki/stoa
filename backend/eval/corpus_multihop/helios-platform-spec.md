# Helios Platform — Technical Specification

> Service spec for the Helios billing-reconciliation platform. Authoritative reference for Helios's
> identity, data layer, error codes, endpoints, limits, dependencies, SLAs, and on-call runbook.

## Service identity

- **Service name:** Helios
- **Function:** billing-reconciliation and settlement platform — it reconciles charges against the
  logistics event record and runs settlement for each billing window.
- **Error code prefix:** `HEL-5xx`. All server-side Helios errors are namespaced under the `HEL-5xx`
  family. The two you will see most often:
  - `HEL-503` — **upstream timeout**: a downstream dependency (most often the logistics event feed)
    failed to respond inside the reconciliation window, so the settlement run is parked for retry.
  - `HEL-507` — **ledger-capacity exceeded**: a single reconciliation batch wrote more rows than the
    per-run cap, so Helios sheds the overflow rows and emits this code.

## Data layer

Helios uses **DynamoDB** as its primary datastore and system of record. The reconciliation and ledger
tables are owned by the Helios team; no other service writes directly to the Helios DynamoDB tables.
A reconciliation run reads the logistics event record, joins it against open ledger entries, and
writes the settled rows back to DynamoDB in a single bounded batch (bounded so a runaway run trips
`HEL-507` rather than exhausting table capacity).

## Hosting region

Helios is hosted in the **Frankfurt** region. The deployment manifests target Frankfurt for both the
compute layer and the regional DynamoDB tables. (Frankfurt was selected over a Milan shortlist
candidate on the strength of a data-residency review.)

## Endpoints

- `POST /v1/reconcile` — kicks off a settlement run for a billing window.
- `GET /v1/run/{id}` — fetches the status of a reconciliation run.
- `GET /v1/health` — liveness probe.

## Rate limits

Reconciliation requests are capped per tenant. Exceeding the cap parks the run and surfaces a
`HEL-503` to the caller until the window clears — Helios prefers to park-and-retry rather than shed,
because a settlement run that silently drops rows is a correctness incident, not just a latency one.

## Dependencies

- **DynamoDB** (system of record — single-writer, owned by the Helios team).
- **the upstream logistics event feed** — supplies the shipment events Helios reconciles against. This
  feed is **on the reconciliation path**: if the feed is slow, runs park with `HEL-503`; if it is
  wrong, settlements are wrong. It is not a reporting-tier feed.

## SLAs

- Reconciliation completion target: each billing window settles within the published settlement SLA.
- Correctness over latency: a parked run (`HEL-503`) inside SLA is preferred to a fast run that sheds
  rows; row-shedding (`HEL-507`) is treated as a defect to be designed out, not an acceptable mode.

## On-call runbook

- **Owner / escalation:** Helios team lead.
- Sustained `HEL-503` indicates a logistics-feed problem — escalate as a co-investigation with the
  upstream-feed integration owner; do **not** simply widen the reconciliation window without checking
  the feed, because that masks a real upstream outage.
- `HEL-507` is page-worthy: it means a reconciliation batch exceeded the per-run row cap, which points
  at either a backlog surge or a missing batch bound; treat as a correctness escalation.

## Reconciliation-run lifecycle

A settlement run is the core unit of work and its lifecycle is documented here because most `HEL-5xx`
incidents map to a stage in it. A `POST /v1/reconcile` for a billing window proceeds through: (1)
window-open, where the open ledger entries for the window are loaded from DynamoDB; (2) event-join,
where the upstream shipment event record is fetched and joined against the open entries — this is
the stage that parks with `HEL-503` if the feed fails to respond inside the reconciliation window;
(3) settlement, where matched entries are settled and the settled rows are computed; and (4)
bounded-write, where the settled rows are written back to DynamoDB in a single bounded batch. The
bound on stage 4 is what trips `HEL-507` — if a run would write more rows than the per-run cap, Helios
sheds the overflow and emits `HEL-507` rather than exhausting table capacity. The whole point of the
Q3 hardening work is to make stage 4 never shed, by keeping runs small and pre-balanced.

## Idempotency and replay

Reconciliation runs are idempotent on the (billing-window, run-id) key: replaying a parked `HEL-503`
run produces the same settled rows, because the join in stage 2 is deterministic given the same
upstream event record. This is why park-and-retry is safe — a retried run cannot double-settle.
Replay is the standard recovery for a `HEL-503`; it is *not* a valid recovery for `HEL-507`, because
a shed run produced an incomplete write and must be re-planned (smaller batch), not blindly replayed.

## Capacity and scaling

DynamoDB capacity is provisioned against the peak reconciliation window, not the average, because a
settlement run is bursty: it reads the window's open entries and the event record, then writes the
settled rows in a tight batch. The per-run row cap (the `HEL-507` bound) exists precisely so a single
runaway run cannot consume the whole table's write capacity and starve concurrent runs for other
tenants. Tenant reconciliation requests are capped to keep any one tenant from monopolizing a window.

## Versioning and compatibility

The Helios API is path-versioned (`/v1/...`). The reconciliation request and run-status schemas are
additive-only within `v1`. The `HEL-5xx` error family is stable: new codes may be added (a future
`HEL-509` for a new park reason, say) but `HEL-503` and `HEL-507` never change meaning. Because
settlements are financial records, schema changes go through a stricter review than the other
platforms in the portfolio.

## Migration notes

Helios has held in the Frankfurt region for the full year — there has been no region migration and
none is planned. (Frankfurt was chosen over a Milan shortlist candidate on a data-residency review at
the start of the year, and that decision has not been revisited.) The only significant migration on
the Helios roadmap is the QuillEngine ledger-balancing module landing in the reconciliation path next
quarter, which changes stage 3/4 internals but not the API surface or the error-code contract.
