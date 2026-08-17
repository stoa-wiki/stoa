# Atlas Platform — Technical Specification

## Service identity

- **Service name:** Atlas
- **Error code prefix:** `ATL-9xx` (all server-side Atlas errors are namespaced under the `ATL-9xx`
  family). The two codes you will see most often:
  - `ATL-900` — **sensor desync**: a tracked asset reported conflicting locations from two sensors
    inside the same window, so Atlas freezes the custody record until the conflict is resolved.
  - `ATL-911` — **custody handoff failed**: an asset transfer between two custody zones could not be
    confirmed by both ends, so Atlas rolls the asset back to its last confirmed owner.

## Data layer

Atlas uses **Cassandra** as its primary datastore. The tracking tables are owned by the Atlas team;
no other service writes directly to the Atlas Cassandra ring.

## Hosting region

Atlas is hosted in the **Cape Town** region. The deployment manifests target Cape Town for both the
compute layer and the regional Cassandra ring.

## Endpoints

- `POST /v1/track` — records a location or custody event for an asset.
- `GET /v1/health` — liveness probe.

## Rate limits

Tracking requests are capped per sensor network. Exceeding the cap drops the lowest-priority events
and surfaces an `ATL-900` if the drop creates a sensor desync.

## On-call

The Atlas custody subsystem is owned at the page-out level by **Priscilla Vanterpool**, the named
escalation contact for any unresolved `ATL-911` custody-handoff failure.

## Dependencies

- **Cassandra** (system of record)
- **Driftwood Signals** event stream (sensor events; on the tracking path)
