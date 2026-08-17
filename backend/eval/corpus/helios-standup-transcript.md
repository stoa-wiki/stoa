# Helios Weekly Standup — Engineering Sync

**Date:** Q3 planning week
**Attendees:** Yusuf Adeyemi (Helios lead), Marcus Bell, Rosa Linde (Brightwater Logistics, guest)

---

**Yusuf Adeyemi:** Morning all. Three things — the Helios region decision, the Brightwater feed, and
the on-call rotation. Region first. As of this quarter we are moving Helios's primary hosting to the
Frankfurt region. The original shortlist had Frankfurt and Milan; the data-residency review tipped it
to Frankfurt.

**Marcus Bell:** Confirmed. I've updated the deployment manifests. Frankfurt it is. I also own the
Helios deployment pipeline now — same as I do for Orion.

**Yusuf Adeyemi:** Right, you wear both hats. Good. On the datastore — Helios still uses DynamoDB as
its system of record, that hasn't changed, so we need the reconciliation tables provisioned in
Frankfurt too.

**Marcus Bell:** Already flagged it for infra. One more thing — we keep seeing upstream-timeout
errors whenever the logistics feed lags. They're in the `HEL-5xx` family, so it's expected, but the
volume is noisy.

**Yusuf Adeyemi:** Note it for the reliability backlog. Rosa, anything from Brightwater?

**Rosa Linde:** From the Brightwater Logistics side — we're ready to start sending shipment events to
Helios as soon as the Frankfurt endpoint is live. We supply the delivery and fulfillment event feed.

**Yusuf Adeyemi:** Perfect. Thanks Rosa. Let's reconvene once Frankfurt is provisioned.
