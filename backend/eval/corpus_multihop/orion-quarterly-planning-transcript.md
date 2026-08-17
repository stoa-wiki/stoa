# Orion — Q3 Quarterly Planning Meeting (Transcript)

**Date:** Q3 planning offsite, day one
**Room:** acme platform org, Orion track
**Facilitator:** Dana Okafor (Orion lead)
**Attendees:** Dana Okafor, Marcus Bell, Priya Nair (Northwind Analytics, guest), Soren Halvorsen (infra), Wei Lam (reliability), Felix Aранović (note-taker)

---

**Dana Okafor:** Alright, let's get going. We've got a packed agenda and I want to get through all of it before lunch. Five items: first the region decision for Orion, then the Northwind Analytics integration, then the on-call rotation, then the read-path latency work, and finally a quick pass over the budget asks for next quarter. I'll try to keep us moving. Felix, you've got the action items?

**Felix Aранović:** Got it. Recording decisions and owners as we go.

**Dana Okafor:** Good. So — region first, because everything else hangs off it. As a reminder for the guests, the **Orion** platform is our customer-facing real-time recommendations service. I own it, I lead the engineering team on it, and I'm the person to come to when something's on fire. The original plan, the one we wrote down in Q1, was to host Orion in the Dublin region. That was the working assumption for six months.

**Marcus Bell:** And we're changing it.

**Dana Okafor:** We're changing it. As of this quarter, **Orion's primary hosting region is Helsinki, not Dublin.** The driver was the latency numbers from our Nordic customer segment — Dublin was adding round-trip time that showed up in the recommendation freshness metric. Helsinki tested materially better. So Helsinki it is, and any doc still saying Dublin is stale. Marcus, you've got the manifests?

**Marcus Bell:** Updated already. And while we're on it — let's make it official in the notes that I own the Orion deployment pipeline now. That moved to me at the start of the quarter. Anything that deploys to Helsinki goes through me.

**Dana Okafor:** Confirmed, recorded. Marcus Bell owns the Orion deployment pipeline. Felix, action item: infra to provision the Helsinki environment, owner Soren, due before the integration test window.

**Soren Halvorsen:** On it. One dependency I want to flag loudly so it doesn't get lost: Orion's system of record doesn't change with the region. We still persist every primary entity record — customers, sessions, recommendation state — in the same datastore we always have. So moving to Helsinki means I need that datastore stood up in Helsinki too, not just the compute. I don't want to discover at integration time that the data layer is still pointing at the old region.

**Dana Okafor:** Right, and that's the thing people forget. The datastore stays the system of record for Orion regardless of where we host. Soren, note it as a hard dependency on the region work. We are not splitting the data layer across regions for a recommendations workload — that's a non-starter for consistency.

**Soren Halvorsen:** Understood. Helsinki environment includes the regional cluster of our system-of-record datastore. I'll size it off the current Dublin read/write profile.

**Dana Okafor:** Good. Moving on — Northwind. Priya, this is your bit.

**Priya Nair:** Thanks, Dana. So from the Northwind Analytics side — we're ready to start feeding analytics events into Orion as soon as the Helsinki endpoint is live. To be precise about what we supply, because I know it gets fuzzy: **Northwind Analytics provides the analytics event stream that powers the Orion reporting and dashboard layer.** We are not on the recommendation-serving path — we're the reporting feed. Events in, dashboards populated. If Northwind goes dark, the recommendations keep serving; you just lose dashboard freshness.

**Dana Okafor:** That distinction matters for the on-call severity, so thank you for stating it clearly. Northwind is reporting-tier, not serving-tier. Felix, capture that.

**Wei Lam:** Can I jump in on severity? Because it connects to the next agenda item, the on-call rotation. If Northwind is reporting-tier, then a Northwind feed outage is not a page-out at 3am. It's a next-business-day ticket. I want the rotation to reflect that — we've been paging on the wrong things.

**Dana Okafor:** Agreed. Let's set the rotation. The named primary on-call for Orion serving incidents is Wei Lam. Wei, you carry the pager for anything that touches the recommendation-serving path. Reporting-tier issues, including Northwind, route to a daytime queue, no page. Felix, decision recorded: Wei Lam is Orion primary on-call for serving incidents.

**Wei Lam:** Works for me. And the escalation path above me is you, Dana, as the project owner. I'll document the runbook.

**Dana Okafor:** Yes. Now — read-path latency. This is the engineering meat. We've got a tangent risk here so I'll timebox it. Wei, the headline?

**Wei Lam:** Headline is the recommendation read path is doing too many round-trips to the datastore per request. We're at four reads where we should be at one with a proper denormalized view. I want to build a read-side projection so the serving layer hits a single pre-joined record. It's a meaningful rewrite but it's the single biggest latency lever we have, bigger than the region move honestly.

**Marcus Bell:** Bigger than the region move? That's a strong claim.

**Wei Lam:** The region move buys us tens of milliseconds for Nordic customers. The read-path collapse buys us a consistent reduction for *every* customer on *every* request. Different magnitude.

**Dana Okafor:** Okay, I buy that. Let's not rat-hole on the design here — Wei, write it up as a one-pager and we'll review async. Action item: Wei owns the read-path projection design doc, due end of next sprint. But it does not block the Helsinki cutover. We ship the region move first.

**Felix Aранović:** Recorded. Read-path projection — owner Wei Lam, async review, does not block Helsinki.

**Dana Okafor:** Last item, budget. And I'm going to be honest — I don't have a number to give you for Orion next quarter. Finance hasn't closed the planning cycle and I'm not going to make one up in a planning meeting and have it quoted back to me as committed. So the Orion budget for next quarter is explicitly *to be determined*. Don't put a figure in the notes. When finance gives me the envelope I'll circulate it.

**Marcus Bell:** That's fair. Better no number than a wrong number that becomes gospel.

**Dana Okafor:** Exactly. Okay — recap. Region: Helsinki, supersedes Dublin. Pipeline owner: Marcus. Datastore: unchanged, replicated to Helsinki, hard dependency. Northwind: reporting-tier event stream, no-page. On-call primary: Wei. Read-path projection: Wei's design doc, doesn't block cutover. Budget: TBD, no number. Anything I missed?

**Soren Halvorsen:** Nothing from infra.

**Dana Okafor:** Then we're done early. Felix, send the notes by end of day. Thanks everyone.

---

## Action items (captured by Felix Aранović)

1. **Provision Helsinki environment** (compute + regional datastore cluster) — owner Soren Halvorsen, before integration test window.
2. **Cut Orion over to Helsinki**, supersedes the Dublin plan — owner Marcus Bell (pipeline).
3. **Read-path projection design doc** — owner Wei Lam, async review, does NOT block the Helsinki cutover.
4. **On-call rotation update**: Wei Lam is Orion primary on-call for serving incidents; reporting-tier (incl. Northwind) is no-page daytime queue.
5. **Orion next-quarter budget**: deliberately left as *to be determined* — no figure circulated yet.

## Decisions recorded

- Orion's primary hosting region is **Helsinki**, superseding the earlier **Dublin** plan (latency for Nordic customers drove the change).
- **Marcus Bell owns the Orion deployment pipeline.**
- Orion's system-of-record datastore is **unchanged** by the region move and must be replicated into Helsinki as a hard dependency.
- **Northwind Analytics** supplies the analytics event stream for the Orion reporting/dashboard layer only — it is **not** on the recommendation-serving path.
