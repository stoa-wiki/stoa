From: Imani Cole <imani.cole@driftwood.example>
To: Tomas Eklund <tomas.eklund@example.com>
Subject: Driftwood Signals x Atlas — sensor event stream integration
Date: Q3, week 2

Hi Tomas,

Imani here from Driftwood Signals. Following up on our conversation about supplying the sensor event
stream for the Atlas asset-tracking platform.

A bit of context on us: Driftwood Signals operates a field sensor-network platform. We provide a
real-time stream of location and proximity events from field sensors — exactly what Atlas needs to
keep its custody records current. My understanding is that this feed sits **on the Atlas tracking
path**, not in a reporting tier, which means our reliability directly affects your custody accuracy.
I want to make sure we scope to that.

On the commercial side, our standard engagement runs on an **annual contract with a per-sensor pricing
tier** — you pay per active sensor in the network, not per event. The rationale is that a sensor
emits a fairly predictable event rate, so per-sensor is more stable for both of us than per-event.
I'll send the formal SOW once we agree the integration scope and the active-sensor count.

The reliability question I have for you: when our feed has a gap, what does Atlas do? I want to
understand the failure mode so we can size our redundancy to your tolerance.

You can reach me directly at imani.cole@driftwood.example.

Best,
Imani Cole
Driftwood Signals

---

From: Tomas Eklund <tomas.eklund@example.com>
To: Imani Cole <imani.cole@driftwood.example>
Subject: RE: Driftwood Signals x Atlas — sensor event stream integration
Date: Q3, week 2

Hi Imani,

Great to connect, and yes — you've got the tiering right.
**Driftwood is on the Atlas tracking path, not reporting-tier.**
Here's the failure mode you asked about, because it's important for sizing your redundancy:

Atlas keeps a custody record — the authoritative "who holds this asset right now." It corroborates
that record against multiple sensor reads. When your feed has a gap, Atlas has fewer corroborating
reads, and if two reads conflict (or a read is missing where it expected one), Atlas raises `ATL-900`
— sensor desync — and *freezes* the custody record until the conflict resolves. A frozen custody
record is a real operational cost for our customers, so a Driftwood gap directly raises our `ATL-900`
rate. That's why your reliability matters so much on this integration.

The worse case is a custody handoff. When an asset moves between zones, both ends must confirm. If a
sensor gap means one end can't confirm, the handoff fails with `ATL-911` and the asset rolls back to
its last confirmed owner. So a gap at the wrong moment doesn't just freeze tracking — it can bounce a
handoff.

On commercials: per-sensor annual pricing is fine for us — agreed it's more stable than per-event for
this workload. Send the SOW with the active-sensor count and we'll review.

For your records: I own the Atlas vendor relationships, so I'm your single point of contact here.

Thanks,
Tomas Eklund

---

From: Imani Cole <imani.cole@driftwood.example>
To: Tomas Eklund <tomas.eklund@example.com>
Subject: RE: RE: Driftwood Signals x Atlas — sensor event stream integration
Date: Q3, week 3

Tomas,

That's exactly the detail I needed — thank you. Knowing that a feed gap raises `ATL-900` and can bounce
a handoff to `ATL-911` tells me we need to size redundancy so we never present a single-sensor view of
a custody-relevant asset. I'll build that into our SOW as a coverage commitment.

Summary for both records:

- **Commercial:** annual contract, **per-sensor** pricing tier (not per-event).
- **Reliability:** Driftwood is on the Atlas tracking path; a feed gap raises Atlas's `ATL-900` sensor-
  desync rate and can bounce a custody handoff to `ATL-911`. Driftwood commits to redundant coverage so
  no custody-relevant asset is seen by a single sensor.
- **Contacts:** Tomas Eklund is the Atlas single point of contact; Imani Cole is the Driftwood single
  point of contact.

SOW with the active-sensor count and the coverage commitment to follow this week.

Best,
Imani Cole
Driftwood Signals

---

From: Tomas Eklund <tomas.eklund@example.com>
To: Imani Cole <imani.cole@driftwood.example>
Subject: RE: RE: RE: Driftwood Signals x Atlas — sensor event stream integration
Date: Q3, week 3

Imani,

The coverage commitment is exactly the right instinct — no custody-relevant asset seen by a single
sensor. That single line removes most of our `ATL-900` exposure, because a desync needs two sources to
disagree (or one to be missing where a second was expected), and redundant coverage means we almost
always have a tiebreaker read available.

Two operational notes for the SOW so our runbooks line up:

First, on detection: when Atlas raises `ATL-900` and the freeze is attributable to a Driftwood gap,
we'll surface that back to you as a feed-attribution signal, so you can see in near-real-time when a
coverage gap is costing us custody freezes. I'd rather we both watch the same signal than argue about
attribution after an incident.

Second, on the handoff case specifically: a custody handoff is a two-phase confirm, and if a Driftwood
gap means the destination zone can't confirm receipt, the handoff fails `ATL-911` and the asset rolls
back to its last confirmed owner. That rollback is safe but operationally expensive for our customers,
so the coverage commitment should weight handoff-zone boundaries especially heavily — those are the
moments a single missing read does the most damage.

Send the SOW with the active-sensor count, the redundant-coverage commitment (weighted to handoff
zones), and the feed-attribution signal, and I'll route it. Pleasure working with a vendor who scopes
to the actual failure mode.

Thanks,
Tomas Eklund

---

From: Imani Cole <imani.cole@driftwood.example>
To: Tomas Eklund <tomas.eklund@example.com>
Subject: RE: RE: RE: RE: Driftwood Signals x Atlas — sensor event stream integration
Date: Q3, week 4

Tomas,

Agreed on both, and the handoff-zone weighting is a genuinely good refinement — concentrating
redundancy where a missing read bounces a handoff to `ATL-911` is a much better use of sensor budget
than blanket uniform coverage. We'll build the SOW that way and wire your feed-attribution signal into
our monitoring so we see the `ATL-900`-attributable gaps as they happen.

Final SOW today: annual term, per-sensor pricing, redundant coverage weighted to custody handoff
zones, and the feed-attribution signal as the shared detection mechanism. Tomas Eklund as the Atlas
single point of contact, Imani Cole as the Driftwood single point of contact.

Looking forward to a clean integration.

Best,
Imani Cole
Driftwood Signals
