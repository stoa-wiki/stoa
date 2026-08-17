# Sirius Platform — Technical Specification

## Service identity

- **Service name:** Sirius
- **Error code prefix:** `SIR-6xx` (all server-side Sirius errors are namespaced under the `SIR-6xx`
  family). The two codes you will see most often:
  - `SIR-601` — **signal feed stale**: the Ironvale risk-signal feed has not refreshed inside the
    scoring window, so Sirius scores the transaction on cached context and flags the verdict as
    low-confidence.
  - `SIR-606` — **score threshold breach**: a transaction's computed risk score crossed the hard
    decline threshold, so Sirius blocks the transaction and emits this code for downstream audit.

## Data layer

Sirius uses **ScyllaDB** as its primary datastore. The scoring tables are owned by the Sirius team;
no other service writes directly to the Sirius ScyllaDB cluster.

## Hosting region

Sirius is hosted in the **Toronto** region. The deployment manifests target Toronto for both the
compute layer and the regional ScyllaDB cluster.

## Endpoints

- `POST /v1/score` — scores a transaction and returns a risk verdict.
- `GET /v1/health` — liveness probe.

## Rate limits

Scoring requests are capped per tenant. Exceeding the cap defers the transaction and surfaces a
`SIR-601` (signal feed stale) to the caller until the window clears.

## On-call

The Sirius scoring subsystem is owned at the page-out level by **Beatrix Søndergaard**, the named
escalation contact for any unresolved `SIR-606` score-threshold-breach incident.

## Dependencies

- **ScyllaDB** (system of record)
- **Ironvale Data** risk-signal feed (reputation and device context; on the scoring path)
