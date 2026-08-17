From: Helena Brandt <helena.brandt@brightwater.example>
To: Gideon Marsh <gideon.marsh@example.com>
Subject: Brightwater Logistics x Helios — event feed integration scope
Date: Q3, week 2

Hi Gideon,

Helena here from Brightwater Logistics. Following up on our call about supplying the shipment event
feed for the Helios reconciliation platform.

A bit of context on us so the rest of the thread makes sense: Brightwater Logistics operates a
logistics-event network. We emit a real-time stream of shipment events — pickups, transfers,
deliveries, exceptions — which is exactly the record Helios reconciles its billing windows against.
I understand from your team that this feed sits directly on the Helios reconciliation path, so I want
to be careful about the commercial and reliability terms before we sign anything.

On the commercial side, our standard engagement is an **annual contract with per-event pricing,
tiered by monthly volume**. The more events you reconcile against, the lower the per-event rate. I'll
send the formal pricing grid once we agree the integration scope, but that's the shape: annual term,
per-event, volume-tiered.

One thing I need from you to scope reliability: what's your reconciliation window? Because if Helios
parks a run when our feed is slow, I want to make sure our refresh cadence fits comfortably inside
your window so we're not the cause of parked runs.

Looking forward to it.

Best,
Helena Brandt
Brightwater Logistics

---

From: Gideon Marsh <gideon.marsh@example.com>
To: Helena Brandt <helena.brandt@brightwater.example>
Subject: RE: Brightwater Logistics x Helios — event feed integration scope
Date: Q3, week 2

Hi Helena,

Thanks — and yes, you've got the relationship exactly right.
**Brightwater is on the Helios reconciliation path, not a reporting-tier feed.**
That distinction drives everything below, so I'm glad you raised it.

To your reliability question: when your feed is slow past our reconciliation window, Helios parks the
settlement run and emits `HEL-503` — upstream timeout — and retries. So a slow Brightwater feed
doesn't corrupt anything, but it does delay settlement, which trips our settlement SLA if it happens
a lot. So your instinct is right: we need your refresh cadence to sit inside our window. I'll get you
the exact window number under NDA, but plan for "comfortably sub-window."

The harder constraint is correctness. If your feed is *wrong* — a shipment event that never happened,
or a missing delivery — then Helios reconciles against bad data and the settlement is wrong, which is
a financial incident on our side, not just a latency blip. So the contract needs an accuracy SLA, not
just an uptime SLA. Can Brightwater commit to an event-accuracy target?

On pricing: annual + per-event + volume-tiered works for us in principle. Send the grid.

One note for your records — I own the Helios vendor relationships, so I'm your single point of contact
for this integration. Anything commercial routes through me.

Thanks,
Gideon Marsh

---

From: Helena Brandt <helena.brandt@brightwater.example>
To: Gideon Marsh <gideon.marsh@example.com>
Subject: RE: RE: Brightwater Logistics x Helios — event feed integration scope
Date: Q3, week 3

Gideon,

Understood on all counts, and the correctness point is fair — a wrong event causing a wrong settlement
is exactly the kind of thing we'd want to be on the hook for, so yes, Brightwater can commit to an
event-accuracy SLA in addition to uptime. I'll have our SLA language drafted into the SOW.

So to summarize where we've landed, for both our records:

- **Commercial:** annual contract, per-event pricing, tiered by monthly volume.
- **Reliability:** Brightwater refresh cadence sits inside the Helios reconciliation window so we
  don't cause `HEL-503` parked runs; we commit to an uptime SLA.
- **Correctness:** Brightwater commits to an event-accuracy SLA, because a wrong event becomes a wrong
  Helios settlement (a financial incident, not a latency one).
- **Contacts:** Gideon Marsh is the Helios single point of contact; Helena Brandt is the Brightwater
  single point of contact.

I'll send the SOW with the pricing grid and both SLA clauses by end of week. Pleasure doing this
properly.

Best,
Helena Brandt
Brightwater Logistics

---

From: Gideon Marsh <gideon.marsh@example.com>
To: Helena Brandt <helena.brandt@brightwater.example>
Subject: RE: RE: RE: Brightwater Logistics x Helios — event feed integration scope
Date: Q3, week 3

Helena,

Perfect summary — that's exactly where we've landed. Two operational additions for the SOW, then I
think we're ready to sign.

First, on detection: an accuracy SLA we can't *measure* is just a promise, so the SOW should reference
a reconciliation-mismatch report. When a Helios settlement run finds a shipment event in your feed that
doesn't match our ledger expectation, we'll log it and surface it back to Brightwater on a regular
cadence, so we both see accuracy drift as it happens rather than discovering it at audit time. That's
the mechanism behind the accuracy SLA, not just the SLA number.

Second, on the integration path itself: your feed will be consumed by the event-join stage of a Helios
reconciliation run. If your feed is late to that stage, the run parks (`HEL-503`) and replays
idempotently when your feed catches up — so a transient Brightwater slowdown costs us settlement
latency but never settlement correctness. That's the safety property I care most about, and it's why
the window-fit term matters: keep your refresh inside our window and a slow day is a parked-and-replayed
run, not a wrong settlement.

Send the SOW with the pricing grid, the uptime SLA, the accuracy SLA, and the mismatch-report cadence,
and I'll route it for signature. Looking forward to it.

Thanks,
Gideon Marsh

---

From: Helena Brandt <helena.brandt@brightwater.example>
To: Gideon Marsh <gideon.marsh@example.com>
Subject: RE: RE: RE: RE: Brightwater Logistics x Helios — event feed integration scope
Date: Q3, week 4

Gideon,

Both additions are sensible and we'll build them in. The reconciliation-mismatch report is actually
something we *want* — getting accuracy drift surfaced back to us continuously makes us better, and it
turns the accuracy SLA into a shared operational practice instead of an adversarial audit clause. I've
asked our integrations team to wire the mismatch feed into our own monitoring on receipt.

Final SOW going out today with everything we agreed: annual term, per-event volume-tiered pricing, an
uptime SLA so we don't cause `HEL-503` parked runs, an event-accuracy SLA because a wrong event becomes
a wrong settlement, and the reconciliation-mismatch report as the detection mechanism. Gideon Marsh as
the Helios single point of contact, Helena Brandt as the Brightwater single point of contact.

Genuinely a pleasure doing this the careful way. Talk soon.

Best,
Helena Brandt
Brightwater Logistics
