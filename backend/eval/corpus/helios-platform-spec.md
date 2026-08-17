# Helios Platform — Technical Specification

## Service identity

- **Service name:** Helios
- **Error code prefix:** `HEL-5xx` (all server-side Helios errors are namespaced under the
  `HEL-5xx` family). The two codes you will see most often:
  - `HEL-503` — **upstream timeout**: a downstream dependency (most often the logistics event feed)
    failed to respond inside the reconciliation window, so the settlement run is parked for retry.
  - `HEL-507` — **ledger-capacity exceeded**: a single reconciliation batch wrote more rows than the
    per-run cap, so Helios sheds the overflow and emits this code.

## Data layer

Helios uses **DynamoDB** as its primary datastore. The reconciliation tables are owned by the Helios
team; no other service writes directly to the Helios DynamoDB tables.

## Hosting region

Helios is hosted in the **Frankfurt** region. The deployment manifests target Frankfurt for both the
compute layer and the regional DynamoDB tables.

## Endpoints

- `POST /v1/reconcile` — kicks off a settlement run for a billing window.
- `GET /v1/health` — liveness probe.

## Rate limits

Reconciliation requests are capped per tenant. Exceeding the cap parks the run and surfaces a
`HEL-503` to the caller until the window clears.

## Dependencies

- **DynamoDB** (system of record)
- **Brightwater Logistics** event feed (shipment events; on the reconciliation path)
