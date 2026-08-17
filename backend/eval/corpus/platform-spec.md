# Orion Platform — Technical Specification

## Service identity

- **Service name:** Orion
- **Error code prefix:** `ORI-4xx` (all client-facing Orion errors are namespaced under the
  `ORI-4xx` family; e.g. `ORI-401` for an unauthenticated recommendation request, `ORI-429` for
  rate limiting).

## Data layer

Orion uses **Aurora** as its primary datastore. The schema is owned by the Orion team; no other
service writes directly to the Orion Aurora cluster.

## Hosting region

Orion is hosted in the **Helsinki** region. The deployment manifests target Helsinki for both the
compute layer and the regional Aurora cluster.

## Endpoints

- `POST /v1/recommendations` — returns ranked recommendations for a session.
- `GET /v1/health` — liveness probe.

## Rate limits

Requests are capped per API key. Exceeding the cap returns `ORI-429`. Sustained abuse trips the
`ORI-403` lockout.

## Dependencies

- **Aurora** (system of record)
- **Northwind Analytics** event stream (reporting only; not on the request path)
