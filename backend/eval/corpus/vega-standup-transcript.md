# Vega Weekly Standup — Engineering Sync

**Date:** Q3 planning week
**Attendees:** Lena Vasquez (Vega lead), Marcus Bell, Otto Brandt (Stonebridge Telemetry, guest)

---

**Lena Vasquez:** Morning everyone. Agenda — the Vega region decision, the Stonebridge integration,
and the on-call rotation. Region first. As of this quarter we are moving Vega's primary hosting to the
Sydney region. The earlier plan had us in Singapore, but the APAC customer base skews toward Australia
and New Zealand, so Sydney wins on latency.

**Marcus Bell:** Confirmed. Manifests updated, Sydney it is. I own the Vega deployment pipeline now —
that's official as of today.

**Lena Vasquez:** Good. On the datastore — Vega still uses CockroachDB as its system of record, no
change there, so we need a CockroachDB cluster in Sydney as well.

**Marcus Bell:** Flagged for infra. Quick note on the status codes — we're seeing a lot of
"delivered, no receipt" outcomes in staging, which are benign `VEG-2xx` results, but they're
inflating the dashboards.

**Lena Vasquez:** Add a filter for it. Otto, anything from Stonebridge?

**Otto Brandt:** From the Stonebridge Telemetry side — we're ready to feed the delivery-health metrics
into Vega as soon as the Sydney endpoint is live. Stonebridge will be the upstream telemetry source for
the dashboards.

**Lena Vasquez:** Perfect. Thanks Otto. Let's reconvene once Sydney is provisioned.
