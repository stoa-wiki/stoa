# Atlas Platform — Technical Specification

> Service spec for the Atlas asset-tracking platform. Authoritative reference for Atlas's identity,
> data layer, error codes, endpoints, limits, dependencies, SLAs, and on-call runbook.

## Service identity

- **Service name:** Atlas
- **Function:** asset-tracking and custody platform — it keeps a real-time custody record of physical
  assets as they move through sensor-covered zones, and arbitrates custody handoffs between zones.
- **Error code prefix:** `ATL-9xx`. All server-side Atlas errors are namespaced under the `ATL-9xx`
  family. The two you will see most often:
  - `ATL-900` — **sensor desync**: a tracked asset reported conflicting locations from two sensors
    inside the same window, so Atlas freezes the custody record until the conflict is resolved.
  - `ATL-911` — **custody handoff failed**: an asset transfer between two custody zones could not be
    confirmed by both ends, so Atlas rolls the asset back to its last confirmed owner.

## Data layer

Atlas uses **Cassandra** as its primary datastore and system of record. The custody and tracking
tables are owned by the Atlas team; no other service writes directly to the Atlas Cassandra ring. The
custody record is the authoritative answer to "who holds this asset right now," so writes to it are
serialized per asset — a contested write surfaces as `ATL-900` rather than silently picking a winner.

## Hosting region

Atlas is hosted in the **Cape Town** region. The deployment manifests target Cape Town for both the
compute layer and the regional Cassandra ring.

## Endpoints

- `POST /v1/track` — records a location or custody event for an asset.
- `POST /v1/handoff` — initiates a custody transfer between two zones (must be confirmed by both
  ends, or it fails with `ATL-911`).
- `GET /v1/health` — liveness probe.

## Rate limits

Tracking requests are capped per sensor network. Exceeding the cap drops the lowest-priority events
and surfaces an `ATL-900` if the drop creates a sensor desync — Atlas would rather drop low-priority
chatter than fall behind on custody-relevant events.

## Dependencies

- **Cassandra** (system of record — single-writer per asset, owned by the Atlas team).
- **the external sensor-event vendor's** sensor event stream — supplies the real-time location and
  proximity events that keep custody records current. This feed is **on the tracking path**: a
  sensor-feed gap directly raises the `ATL-900` desync rate, because Atlas is reconciling fewer
  corroborating sensor reads.

## SLAs

- Custody-record correctness target: the custody record reflects the true holder within the published
  confirmation window after a handoff.
- Custody correctness is prioritized over tracking-event throughput — under pressure Atlas sheds
  low-priority tracking chatter (`ATL-900` if it desyncs) before it will accept an unconfirmed handoff
  (`ATL-911`).

## On-call runbook

- **Named escalation contact (custody-handoff failures):** Priscilla Vanterpool. She is the page-out
  for any unresolved `ATL-911` custody-handoff failure, and the person who decides whether to force a
  rollback to the last confirmed owner or hold the asset frozen pending manual resolution.
- Sustained `ATL-900` desync points at a sensor-feed problem — escalate as a co-investigation with
  the sensor-event vendor's integration owner.

## The custody record and the handoff protocol

The custody record is the heart of Atlas and the source of most of its hard cases, so it is documented
in detail here. For each tracked asset, the custody record names exactly one current holder (a zone)
and the timestamp of the last confirmed event. Writes to a single asset's custody record are
serialized — Atlas will not let two events race to claim the same asset — and a contested write does
not silently pick a winner; it surfaces `ATL-900` so a human or a resolution policy decides.

A custody handoff (`POST /v1/handoff`) is a two-phase protocol: the source zone proposes a transfer,
the destination zone must confirm receipt, and only when *both* ends acknowledge does the custody
record update to the new holder. If either end fails to confirm inside the confirmation window — often
because a sensor gap means one end never saw the asset arrive — the handoff fails with
`ATL-911` and the asset rolls back to its last confirmed owner. The rollback is deliberate: an asset
with an *unconfirmed* holder is worse than an asset that stayed put, because downstream systems trust
the custody record as authoritative.

## Conflict resolution

When `ATL-900` freezes a custody record, resolution follows a fixed precedence: first, Atlas waits for
a corroborating sensor read that breaks the tie; if none arrives inside the freeze window, the
conflict escalates to the named on-call (see runbook), who can force the record to a chosen holder.
Atlas never auto-resolves a desync by majority vote, because a wrong custody decision is a custody
*incident*, not a tracking blip — the platform prefers a frozen-but-correct record to a guessed one.

## Capacity and scaling

Atlas scales the tracking ingest horizontally; the Cassandra ring is sized for the steady-state event
rate plus headroom for sensor bursts. The per-sensor-network rate cap exists so a misbehaving sensor
network cannot flood the ring and starve custody-relevant writes — under pressure Atlas sheds
low-priority tracking chatter first and only raises `ATL-900` if a shed actually creates a desync.
Custody writes are never shed; they are the highest-priority class.

## Versioning and compatibility

The Atlas API is path-versioned (`/v1/...`). The track and handoff request schemas are additive-only
within `v1`. The `ATL-9xx` error family is stable; `ATL-900` and `ATL-911` never change meaning, and
new codes are only added, never repurposed. The two-phase handoff protocol is itself versioned
separately from the API, so a future three-phase protocol could ship without a `v2` of the endpoint.

## Migration notes

Atlas has held in the Cape Town region for the full year, co-located with its Cassandra ring; there
is no region migration on the roadmap. The data layer and compute are co-located because the custody
write path serializes per asset and cannot tolerate a cross-region write round-trip on a contested
custody event.
