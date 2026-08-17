# Vega — Architecture Review Board (Transcript)

**Date:** Q3, architecture review board
**Track:** acme platform org, Vega (notifications) track
**Chair:** Yusuf Demir (Vega lead)
**Attendees:** Yusuf Demir, Marcus Bell, Otto Brandt (Stonebridge Telemetry, guest), Camila Reyes (channels), Hiro Watanabe (reliability), Greta Solheim (note-taker)

---

**Yusuf Demir:** Thanks for making the slot, everyone. This is the architecture review board for Vega, so the format is: we put the proposed design on the table, the board pokes holes in it, and we leave with a recorded verdict — approved, approved-with-conditions, or back-to-drawing-board. Greta's on notes. Let me set context for the guest first.

**Greta Solheim:** Ready when you are.

**Yusuf Demir:** So — I'm Yusuf, I lead **Vega**, which is the notifications platform. Vega takes a notification request from any internal service, picks the right channel — push, email, SMS — and delivers it, then tracks the outcome. Everything you'll hear about today is about making that delivery-and-tracking loop more reliable. Otto's here from Stonebridge, who I'll bring in shortly. Camila owns the channel adapters, Hiro owns reliability. Let's get into the design.

**Camila Reyes:** I'll drive the design walk-through. The proposal is to add a per-channel circuit breaker. Today, when a channel goes momentarily unavailable, Vega queues the notification for retry and returns `VEG-201` — queued-for-retry — to the caller. That works, but under a sustained channel outage we keep hammering the dead channel and the retry queue backs up. The circuit breaker trips after N consecutive failures, fast-fails to `VEG-201` without touching the channel, and probes periodically to reset.

**Hiro Watanabe:** What happens to the delivered-but-no-receipt case? Because that's a different code.

**Camila Reyes:** Right — `VEG-204`, delivered-no-receipt, is unaffected. That's when the channel *accepts* the notification but the recipient device never returns a read receipt in the tracking window. The circuit breaker only triggers on channel-level failures, not on missing receipts. `VEG-204` is a tracking outcome, not a channel failure, so it's out of scope for the breaker.

**Yusuf Demir:** Good distinction. Board, hold that thought. Otto, this is a good moment for the Stonebridge piece, because the breaker decision depends on telemetry.

**Otto Brandt:** Sure. So to be precise about what **Stonebridge Telemetry** supplies, because it's easy to over-scope us: **Stonebridge provides the delivery-health metrics stream for Vega's reporting layer.** Per-channel success rates, latency percentiles, receipt rates. We are reporting-tier — we are *not* on the delivery path. Vega delivers notifications with or without us. But your circuit breaker wants to make a tripping decision based on channel health, and the cleanest channel-health signal you have is the Stonebridge metrics stream. So there's a design question: does the breaker read live from a reporting-tier feed?

**Hiro Watanabe:** That's the hole I was going to poke. If the breaker depends on a reporting-tier feed, you've just made a reporting-tier outage able to affect the delivery path. That inverts the tiering.

**Yusuf Demir:** Agreed, that's a real problem. The breaker must trip off Vega's *own* in-process failure counts, not off Stonebridge. Stonebridge is for humans looking at dashboards and for post-hoc analysis, not for hot-path control decisions. Camila, condition on the approval: the breaker uses local failure counts only; Stonebridge stays reporting-tier and off the control path.

**Camila Reyes:** Accepted. Local counts only. Stonebridge is observability, not control.

**Yusuf Demir:** Good. Greta, record that as approved-with-conditions. Now — operational ownership, because the board likes to nail down who carries the pager before approving anything. Hiro?

**Hiro Watanabe:** The named escalation contact for Vega delivery incidents — anything where notifications aren't going out — is **Rosalind Achterberg**. If a channel is down and the breaker's tripping and customers aren't getting notified, Rosalind is the page-out. She's the one who decides whether to fail over channels or accept the degradation.

**Yusuf Demir:** Confirmed. Greta: Rosalind Achterberg is the named escalation contact for Vega delivery incidents. And to be explicit, reporting-tier issues — a Stonebridge feed gap, a dashboard going stale — are *not* a Rosalind page. Those are daytime tickets. We do not page humans for missing dashboards.

**Greta Solheim:** Recorded. Rosalind Achterberg — escalation for delivery incidents; reporting-tier is no-page.

**Marcus Bell:** Can I get my piece on the record while we're doing ownership? I own the Vega deployment pipeline now. Same as a couple of the sibling platforms — it consolidates the deploy tooling under one owner. So when the circuit-breaker change ships, it goes out through me.

**Yusuf Demir:** Noted and recorded — Marcus Bell owns the Vega deployment pipeline. Alright, last thing, a tangent I want to timebox because it always eats the meeting: the multi-region question. People keep asking when Vega goes multi-region. The answer for this quarter is: we're not. Vega stays single-region for now. The notification workload doesn't have the residency pressure that, say, the fraud-scoring side has, so multi-region is a next-year conversation, not this quarter's. I don't want a multi-region design on the roadmap yet. Hiro, if someone files it, redirect to me.

**Hiro Watanabe:** Will do.

**Yusuf Demir:** And on budget — before anyone asks — I don't have a next-quarter Vega budget number to share. It's unset until the org closes planning. Don't quote a figure. Recap: circuit breaker approved-with-conditions, local counts only, Stonebridge stays reporting-tier and off the control path. `VEG-204` out of breaker scope. Escalation contact for delivery incidents is Rosalind Achterberg. Pipeline owner is Marcus. Multi-region: not this quarter. Budget: unset. We good?

**Camila Reyes:** Good.

**Hiro Watanabe:** Good.

**Yusuf Demir:** Then we close. Greta, notes by EOD. Thanks all.

---

## Action items (captured by Greta Solheim)

1. **Implement the per-channel circuit breaker** using Vega's local in-process failure counts only — Stonebridge stays reporting-tier and off the hot-path control decision. Owner: Camila Reyes.
2. **Record escalation ownership** — Rosalind Achterberg is the named contact for Vega delivery incidents.
3. **Record pipeline ownership** — Marcus Bell owns the Vega deployment pipeline.

## Decisions recorded

- Per-channel circuit breaker is **approved-with-conditions**: it must trip off Vega's own local failure counts; the Stonebridge feed stays reporting-tier and off the control path.
- `VEG-204` (delivered, no receipt) is **out of scope** for the breaker — it is a tracking outcome, not a channel failure.
- **Rosalind Achterberg** is the named escalation contact for Vega delivery incidents; reporting-tier issues are no-page.
- **Marcus Bell owns the Vega deployment pipeline.**
- **Stonebridge Telemetry** supplies Vega's delivery-health metrics stream for the **reporting layer only** — it is not on the delivery path.
- Vega stays **single-region** this quarter; multi-region is deferred to next year.
