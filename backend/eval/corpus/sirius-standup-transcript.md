# Sirius Weekly Standup — Engineering Sync

**Date:** Q3 planning week
**Attendees:** Naoki Tanaka (Sirius lead), Marcus Bell, Soraya Raman (Ironvale Data, guest)

---

**Naoki Tanaka:** Morning all. Agenda — the Sirius region decision, the Ironvale integration, and the
on-call rotation. Region first. As of this quarter we are moving Sirius's primary hosting to the
Toronto region. The earlier plan put us in São Paulo, but the data-residency review for North American
card traffic tipped it to Toronto.

**Marcus Bell:** Confirmed. Manifests updated, Toronto it is. I own the Sirius deployment pipeline now —
same arrangement as the other platforms.

**Naoki Tanaka:** Good. On the datastore — Sirius still uses ScyllaDB as its system of record, no
change there, so we need a ScyllaDB cluster stood up in Toronto as well.

**Marcus Bell:** Flagged for infra. One thing — during the load tests we keep tripping signal-feed-stale
errors whenever the upstream feed lags. They're in the `SIR-6xx` family, so it's expected, but they
inflate the low-confidence verdict count.

**Naoki Tanaka:** Note it for the reliability backlog — we may need a longer cache window. Soraya,
anything from Ironvale?

**Soraya Raman:** From the Ironvale Data side — we're ready to start streaming risk signals into Sirius
as soon as the Toronto endpoint is live. Ironvale will be the upstream reputation and device-context
source for the scoring layer.

**Naoki Tanaka:** Perfect. Thanks Soraya. Let's reconvene once Toronto is provisioned.
