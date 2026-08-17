# Vega Platform — Technical Specification

## Service identity

- **Service name:** Vega
- **Status code family:** `VEG-2xx` (Vega reports notification outcomes as `VEG-2xx` status codes).
  The two you will see most often:
  - `VEG-204` — **delivered, no receipt**: the notification was accepted by the channel but the
    recipient device returned no read receipt within the tracking window.
  - `VEG-201` — **queued for retry**: the channel was momentarily unavailable, so Vega has queued the
    notification for a later delivery attempt.

## Data layer

Vega uses **CockroachDB** as its primary datastore. The notification tables are owned by the Vega
team; no other service writes directly to the Vega CockroachDB cluster.

## Hosting region

Vega is hosted in the **Sydney** region. The deployment manifests target Sydney for both the compute
layer and the regional CockroachDB cluster.

## Endpoints

- `POST /v1/notify` — enqueues a notification for delivery.
- `GET /v1/health` — liveness probe.

## Rate limits

Notification requests are capped per channel. Exceeding the cap defers delivery and returns a
`VEG-201` (queued for retry) to the caller.

## Dependencies

- **CockroachDB** (system of record)
- **Stonebridge Telemetry** metrics stream (reporting only; not on the delivery path)
