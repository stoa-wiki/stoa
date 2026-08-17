# Atlas Weekly Standup — Engineering Sync

**Date:** Q3 planning week
**Attendees:** Tomas Eklund (Atlas lead), Marcus Bell, Imani Cole (Driftwood Signals, guest)

---

**Tomas Eklund:** Morning team. Agenda — the Atlas region decision, the Driftwood integration, and the
on-call rotation. Region first. As of this quarter we are moving Atlas's primary hosting to the Cape
Town region. We had Nairobi on the shortlist, but the existing infra footprint in Cape Town made it
the cheaper and faster path.

**Marcus Bell:** Confirmed. Manifests updated, Cape Town it is. I own the Atlas deployment pipeline
now — same arrangement as the other platforms.

**Tomas Eklund:** Good. On the datastore — Atlas still uses Cassandra as its system of record, no
change, so we need a Cassandra ring stood up in Cape Town as well.

**Marcus Bell:** Flagged for infra. One issue — we're getting sensor-desync errors from the `ATL-9xx`
family during the load tests whenever two sensors report at once. Expected behavior, but the freeze
logic is aggressive.

**Tomas Eklund:** Tune the freeze window, note it for the backlog. Imani, anything from Driftwood?

**Imani Cole:** From the Driftwood Signals side — we're ready to feed sensor events into Atlas as soon
as the Cape Town endpoint is live. Driftwood will be the upstream event source for the tracking layer.

**Tomas Eklund:** Perfect. Thanks Imani. Let's reconvene once Cape Town is provisioned.
