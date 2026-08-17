# Orion Weekly Standup — Engineering Sync

**Date:** Q3 planning week
**Attendees:** Dana Okafor (Orion lead), Marcus Bell, Priya Nair (Northwind Analytics, guest)

---

**Dana Okafor:** Morning everyone. Quick agenda — Orion region decision, the Northwind integration, and the on-call rotation. Let's start with the region. As of this quarter we are moving Orion's primary hosting to the Helsinki region. I know the original plan was Dublin, but latency numbers from the Nordic customers pushed us north.

**Marcus Bell:** Confirmed on my side. I've updated the deployment manifests. Helsinki it is.

**Dana Okafor:** Good. Marcus, you own the Orion deployment pipeline now — that's official as of today.

**Marcus Bell:** Got it. One thing — the Orion service still depends on the Aurora datastore for its primary records. That dependency hasn't changed, so the Helsinki move means we need an Aurora cluster in that region too.

**Dana Okafor:** Right. Aurora stays the system of record for Orion. Flag that for the infra team.

**Priya Nair:** From the Northwind side — we're ready to start feeding analytics events into Orion whenever the Helsinki endpoint is live. Northwind Analytics will be the upstream data source for the dashboards.

**Dana Okafor:** Perfect. Priya, thanks for joining. Let's reconvene next week once Helsinki is provisioned.
