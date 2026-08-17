# Sirius — Monthly Incident Review & Roadmap Sync (Transcript)

**Date:** Q3, monthly review
**Track:** acme platform org, Sirius (fraud-scoring) track
**Chair:** Naoki Tanaka (Sirius lead)
**Attendees:** Naoki Tanaka, Marcus Bell, Ines Carvalho (Ironvale Data, guest), Bartholomew Quince (reliability), Lena Voss (compliance), Theo Mbeki (note-taker)

---

**Naoki Tanaka:** Welcome, everyone. Standard monthly format — we walk the incidents from the last period, pull out the themes, then spend the back half on the roadmap. Three incidents this month, all in the `SIR-6xx` family, all the same root cause, which is convenient for once. Theo's taking notes.

**Theo Mbeki:** Ready.

**Naoki Tanaka:** Quick framing for the guest. I'm Naoki, I lead **Sirius**, our fraud-scoring platform. Sirius scores transactions in real time and either approves them, declines them, or flags them for review. When you hear me say "the scoring path," that's the hot path every transaction goes through. Lena's here from compliance because fraud scoring lives and dies on data-residency rules, and Ines is from Ironvale, who I'll get to. Bart owns reliability. Let's walk the incidents.

**Bartholomew Quince:** All three were `SIR-601` — signal-feed-stale. The pattern: the upstream risk-signal feed didn't refresh inside the scoring window, so Sirius fell back to flagging the verdict low-confidence rather than scoring against stale data. Which is the *correct* behavior — we'd rather flag low-confidence than score on stale signals — but three in a month means the feed refresh is too tight against our window.

**Naoki Tanaka:** And the feed in question is Ironvale's. Ines, this is your cue.

**Ines Carvalho:** Right. So to be clear about the relationship, since I know it gets garbled in handoffs: **Ironvale Data supplies the risk-signal feed that Sirius enriches every transaction against before scoring.** We're on the hot path — unlike a reporting feed, if Ironvale is stale, Sirius's verdicts degrade in real time. That's exactly the `SIR-601` you're seeing. On our side, we refresh on a fixed cadence, and your scoring window is currently narrower than our cadence in the tail. That's the mismatch.

**Bartholomew Quince:** So the fix is either you refresh faster or we widen the window.

**Ines Carvalho:** Widening your window is cheaper than us changing cadence, and it's within your `SIR-601` tolerance. I'd start there.

**Naoki Tanaka:** Agreed. Bart, action item: widen the scoring window to swallow Ironvale's refresh tail, measure the `SIR-601` rate after. Owner you, due this sprint. That's the reliability-backlog item for the month.

**Theo Mbeki:** Recorded. Widen scoring window for the Ironvale refresh tail — owner Bartholomew Quince, this sprint, to reduce `SIR-601` signal-feed-stale verdicts.

**Naoki Tanaka:** Good. Now — roadmap. Two things. First, ownership housekeeping. Marcus, you took something over.

**Marcus Bell:** Yeah. Make it official in the notes: **I own the Sirius deployment pipeline now.** It moved to me this quarter. That's the same hat I wear for a couple of the other platforms, so it consolidates the deploy tooling. Practically, it unblocked the region migration we did — I'll let Naoki cover the region since that's the bigger story.

**Naoki Tanaka:** Right, the region. This is the headline roadmap item and I want it crystal clear because there's stale documentation floating around. For the first half of the year, the plan was to launch Sirius in the São Paulo region. That was the assumption everyone was working against. **As of this quarter, the decision changed: Sirius's primary hosting region is now Toronto.** The driver was the data-residency review for North American card traffic — Lena's team ran it — and it came down in favor of Toronto. São Paulo is superseded. If you find a doc that says Sirius launches in São Paulo, it is out of date, full stop.

**Lena Voss:** I'll add the compliance angle since it's the *why*. North American card traffic has residency obligations that São Paulo couldn't satisfy cleanly — we'd have been doing contortions to keep the data in-region. Toronto satisfies it natively. So this wasn't a latency or cost call, it was a residency call. That's important for anyone who later asks "why didn't we pick the cheaper region" — because the cheaper region was non-compliant.

**Naoki Tanaka:** Well put. Theo, decision: Sirius primary region is Toronto, supersedes São Paulo, driver is the North American card-traffic data-residency review.

**Theo Mbeki:** Recorded.

**Naoki Tanaka:** Second roadmap item, and this is the fun one — we're rolling **TalonScore** into the scoring path next quarter. TalonScore is an adaptive-thresholding module. Right now our decline threshold is a static number we tune by hand every few weeks. TalonScore makes the decline threshold tune itself against recent fraud patterns — so when a fraud wave hits, the threshold tightens automatically, and when things are calm it relaxes to reduce false declines. It's the single biggest accuracy lever on the roadmap.

**Bartholomew Quince:** Does TalonScore touch the `SIR-601` path? Because if it's making decisions off the Ironvale feed and the feed is stale, the adaptive threshold could chase noise.

**Naoki Tanaka:** Good instinct, and the answer is: TalonScore only adapts on high-confidence verdicts. A `SIR-601` low-confidence verdict is excluded from the signal TalonScore learns from. So a stale feed can't poison the threshold — it just gets ignored by the adaptive layer. That's by design.

**Bartholomew Quince:** That satisfies me.

**Naoki Tanaka:** Last thing, then we're done. Compliance asked about the Sirius headcount plan for next quarter and I want to be careful here — I do not have an approved headcount number, and I'm not going to invent one in this meeting. So the Sirius next-quarter headcount is *not yet determined*. Theo, do not record a number. When the org closes planning I'll bring it back.

**Lena Voss:** Appreciated. I'd rather have "TBD" than a number that gets treated as committed.

**Naoki Tanaka:** Exactly the trap I'm avoiding. Recap, then we close. Incidents: three `SIR-601`, root cause Ironvale refresh-tail vs scoring window, fix is widen the window — Bart owns. Pipeline ownership: Marcus. Region: Toronto, supersedes São Paulo, residency-driven. Roadmap: TalonScore adaptive thresholding next quarter, learns only on high-confidence verdicts. Headcount: TBD, no number. Done — thanks all.

---

## Action items (captured by Theo Mbeki)

1. **Widen the Sirius scoring window** to absorb the Ironvale refresh tail — owner Bartholomew Quince, this sprint, to reduce `SIR-601` signal-feed-stale verdicts.
2. **Record the pipeline ownership change** — Marcus Bell owns the Sirius deployment pipeline.
3. **TalonScore rollout** into the scoring path — next quarter; adaptive decline-threshold tuning; learns only on high-confidence verdicts (excludes `SIR-601` low-confidence verdicts).

## Decisions recorded

- Sirius's primary hosting region is **Toronto**, superseding the earlier **São Paulo** plan; the driver was the North American card-traffic **data-residency review** (a compliance call, not latency or cost).
- **Marcus Bell owns the Sirius deployment pipeline.**
- **Ironvale Data** supplies the risk-signal feed that Sirius enriches transactions against before scoring; it is on the hot scoring path (a stale feed degrades verdicts in real time as `SIR-601`).
- Sirius next-quarter **headcount** is deliberately left as **not yet determined** — no number recorded.
