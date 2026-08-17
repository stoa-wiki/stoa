# Vega — Per-Channel Circuit Breaker Design Doc

This is the design narrative for the per-channel circuit breaker that the Vega architecture review
board approved-with-conditions this quarter. It explains the problem, the design, the conditions the
board imposed, and the reasoning — in prose, as a design doc. The terse operational facts (status
codes, datastore, region) live in the Vega spec; this is the design story.

## The problem

Vega is the notifications platform: it accepts a notification request, picks a channel, delivers, and
tracks the outcome. **Vega is led by Yusuf Demir.** Today, when a delivery channel goes momentarily
unavailable, Vega queues the notification for retry and returns `VEG-201` (queued for retry) to the
caller. That is correct for a *momentary* outage. But under a *sustained* channel outage, the current
behavior is pathological: Vega keeps hammering the dead channel, the retry queue backs up, and latency
balloons for every notification routed to that channel. We need to fail fast on a channel we already
know is down, instead of discovering it's down on every single attempt.

## The design: HarborGate

The solution is a per-channel circuit breaker we're calling **HarborGate**. HarborGate maintains a
per-channel failure counter from Vega's own in-process delivery attempts. After N consecutive
failures on a channel, HarborGate *trips* — the channel's circuit opens, and subsequent notifications
to that channel fast-fail straight to `VEG-201` without touching the channel at all. HarborGate then
sends periodic probe requests; once a probe succeeds, the circuit closes and normal delivery resumes.
The win is that a sustained channel outage costs one probe-interval of latency instead of a full
timeout on every notification.

A deliberate scoping decision: **HarborGate trips only on channel-level delivery failures, never on
`VEG-204` (delivered, no receipt).** `VEG-204` means the channel *accepted* the notification but the
recipient device returned no read receipt in the tracking window — that's a tracking-quality outcome,
not a channel failure, so it must not count toward tripping the breaker. Conflating the two would trip
the breaker on healthy channels whose recipients simply aren't reading, which would be a self-inflicted
outage.

## The condition the board imposed

The architecture review board approved HarborGate **with one binding condition**, and it's the most
important decision in this doc: **HarborGate must derive its failure counts from Vega's own local
in-process counters, never from the Stonebridge Telemetry feed.** The temptation was real — Stonebridge
supplies a per-channel delivery-health metrics stream, and it would have been convenient to trip the
breaker off Stonebridge's channel success rates. The board rejected that, because Stonebridge is
reporting-tier and off the delivery path. Reading a reporting-tier feed to make a hot-path control
decision would invert the tiering: a Stonebridge outage — which should be a no-page dashboard issue —
would suddenly be able to disrupt live notification delivery. So the rule is firm: **Stonebridge stays
observability, never control.** HarborGate is blind to Stonebridge by design.

## On-call implications

When HarborGate trips and notifications aren't going out, that is a delivery incident, and the named
escalation contact for Vega delivery incidents is **Rosalind Achterberg** — she decides whether to
force a channel failover or accept the degradation. A tripped breaker that's correctly fast-failing a
genuinely-dead channel is *not* itself an incident; the incident is the channel being down. By
contrast, a Stonebridge feed gap remains a no-page daytime ticket, consistent with the tiering rule.

## What this design does not do

HarborGate does not make Vega multi-region — that's deferred this quarter. It does not change the
`VEG-201` / `VEG-204` semantics; it only changes *when* `VEG-201` is returned (immediately, on an open
circuit, rather than after a per-attempt timeout). And it does not touch the system-of-record journal:
every notification lifecycle event is still journaled exactly as before, so a tripped-breaker
fast-fail is still recorded as a `VEG-201` outcome and is fully reconstructable after the fact.

## Alternatives the board rejected

It's worth recording what HarborGate is *not*, because each alternative was considered and rejected for
a reason that sharpens the design. We rejected a *global* circuit breaker (one breaker for all
channels) because a single dead channel would then fast-fail notifications bound for healthy channels —
the blast radius is wrong; the breaker must be per-channel. We rejected a *time-based* trip (open the
circuit if the channel has been failing for T seconds) in favor of a *count-based* trip (N consecutive
failures), because a count-based rule reacts proportionally to actual traffic rather than to wall-clock
time on a low-volume channel. And, most importantly, we rejected trip-on-Stonebridge — sourcing the
failure signal from the reporting-tier delivery-health feed — for the tiering-inversion reason that
became the binding board condition. Each rejection is really the same instinct: keep the control
decision local, proportional, and scoped to exactly the channel in question.

## Failure modes of HarborGate itself

Designing for failure means asking what happens when the safety mechanism *itself* misbehaves. Two
cases. First, a *false trip*: HarborGate opens a circuit on a channel that was only briefly flaky. The
cost is bounded — notifications to that channel fast-fail to `VEG-201` for one probe interval, then the
probe succeeds and the circuit closes. Because `VEG-201` already means "queued for retry," a false trip
degrades gracefully into the existing retry path rather than dropping anything. Second, a *stuck-open*
circuit: a probe path that itself fails would keep a healthy channel circuit-open. The mitigation is
that the probe uses the same delivery path as real traffic, so a probe can only fail if real delivery
would also fail — there is no separate probe path to rot. If both somehow fail, the escalation contact
(Rosalind Achterberg) is paged on the resulting delivery incident, and a human can force the circuit
closed.

## Why ship it conservatively

The threshold N and the probe interval start conservative — a high N and a short probe interval — so
HarborGate is reluctant to trip and quick to recover. The reasoning is asymmetric risk: a breaker that
trips too eagerly causes self-inflicted `VEG-201` deferrals on healthy channels (a visible, customer-
affecting regression), whereas a breaker that trips a little late just means a few extra per-attempt
timeouts before it kicks in (the pre-HarborGate status quo, which was tolerable). When the risks are
asymmetric, you tune toward the cheaper failure. We can tighten N once we've watched the trip behavior
on real traffic.

## Next steps

Implement HarborGate behind a per-channel flag, validate the trip/probe/reset cycle in staging, and
ship it through the consolidated deploy pipeline. The failure-count threshold N and the probe interval
are tunable per channel and will be set conservatively at first to avoid false trips.
