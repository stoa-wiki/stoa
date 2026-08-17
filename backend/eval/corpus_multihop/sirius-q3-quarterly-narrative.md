# Sirius — Q3 Quarterly Narrative

This is the quarterly narrative for the Sirius fraud-scoring platform. It records the headline
decisions, the reasoning behind them, and the roadmap, in flowing prose. The crisp facts (error
codes, datastore, endpoints) live in the Sirius spec; this is the story.

## What Sirius is, and why the quarter mattered

Sirius scores transactions for fraud in real time — approve, decline, or flag-for-review — on the hot
path of every transaction. **Sirius is led by Naoki Tanaka.** Q3 was a consequential quarter because
two things landed at once: a region decision that had been pending for half a year, and a clear-eyed
view of the platform's dominant failure mode.

## The region decision: Toronto supersedes São Paulo

For the first half of the year, the working plan was to launch Sirius in the São Paulo region.
**As of this quarter, that decision changed: Sirius's primary hosting region is now Toronto.**
The driver was not latency and not cost — it was a data-residency review for North American card
traffic. São Paulo could not satisfy the residency obligations on that traffic cleanly; Toronto
satisfies them natively.
This is worth stating plainly because the cheaper region was the non-compliant one, so anyone who
later asks "why not the cheaper region" should understand the answer is "because it was
non-compliant." This supersedes the earlier São Paulo plan; any document still naming São Paulo as the
Sirius region is out of date.

## The dominant failure mode: signal-feed-stale

The technical story of the quarter was getting honest about `SIR-601` — signal-feed-stale. Sirius
enriches every transaction against an upstream risk-signal feed before scoring. When that feed doesn't
refresh inside the scoring window, Sirius does the *correct* thing: rather than score against stale
data, it flags the verdict low-confidence and emits `SIR-601`. The behavior is right, but the
*frequency* was too high — the upstream feed's refresh cadence had a tail that fell outside our
scoring window. The fix we committed to is to widen the scoring window to swallow that refresh tail,
which is cheaper than forcing the vendor to refresh faster and stays within our `SIR-601` tolerance.

We named this the **signal-freshness compact**: the standing agreement that Sirius will hold its
scoring window wide enough to absorb the upstream feed's worst-case refresh tail, and in exchange will
treat any `SIR-601` that occurs inside that compact as a genuine upstream incident worth escalating,
not as expected noise to be tuned away. The phrase exists so the team stops casually widening the
window every time `SIR-601` ticks up — the compact draws the line once.

## The roadmap: TalonScore

The marquee roadmap item is **TalonScore**, an adaptive-thresholding module rolling into the scoring
path next quarter. Today, the decline threshold is a static number tuned by hand every few weeks.
TalonScore makes the decline threshold tune itself against recent fraud patterns — tightening
automatically during a fraud wave and relaxing during calm periods to cut false declines. The
non-obvious design decision: **TalonScore only learns from high-confidence verdicts.** A `SIR-601`
low-confidence verdict is excluded from the signal TalonScore adapts on, so a stale upstream feed can
never poison the adaptive threshold — it simply gets ignored by the learning layer. That exclusion is
what makes the signal-freshness compact and TalonScore safe to ship in the same quarter.

## What we deliberately left open

We did not commit a next-quarter headcount for Sirius. A number was requested in planning and Naoki
declined to invent one before the org closes its planning cycle, so the Sirius headcount remains
deliberately unstated. Better an honest "to be determined" than a guessed figure that gets quoted back
as a commitment.

## Why the two big items reinforce each other

The non-obvious thing about Q3 is that the region decision and the TalonScore design are not
independent — they are two faces of the same discipline about *trustworthy inputs*. The region move
was about keeping the *data* trustworthy under regulation: Toronto satisfies residency natively, so
Sirius isn't doing contortions that risk a compliance gap. TalonScore is about keeping the *adaptive
threshold* trustworthy under bad inputs: it learns only from high-confidence verdicts, so a stale feed
can't teach it the wrong lesson. In both cases the principle is the same — never let an untrustworthy
input quietly corrupt a downstream decision. Read that way, the signal-freshness compact, the residency
call, and the high-confidence-only learning rule are one philosophy applied three times.

## The escalation posture

A point worth recording for the next on-call rotation: under the signal-freshness compact, `SIR-601` is
no longer "expected noise." That changes the escalation posture. Previously a tick-up in `SIR-601` got
absorbed by quietly widening the scoring window — which felt harmless but actually hid a real
upstream-reliability signal. Now the window is held at the compact width, and a `SIR-601` *inside* that
width is treated as a genuine Ironvale incident worth escalating as a co-investigation with the feed
owner. The behavioral change is subtle but important: the team stops papering over upstream flakiness
and starts surfacing it. This is the same "no silent failures" instinct the rest of the org applied to
tiering — make the real problem loud instead of tuning it into invisibility.

## What we are watching

The risk we're carrying into next quarter is that TalonScore, by tuning the decline threshold
automatically, removes a human checkpoint that used to catch subtle drift. The mitigation is that
TalonScore's adjustments are bounded and logged, and a human reviews the threshold trajectory weekly —
so the automation is *adaptive within guardrails*, not unsupervised. We would rather ship a bounded
automation we can audit than an unbounded one we have to trust blindly, especially on a fraud-decline
threshold where a wrong move means either letting fraud through or declining good customers.

## Next quarter

Ship TalonScore into the scoring path; hold the signal-freshness compact so `SIR-601` becomes a real
incident signal rather than tolerated noise; and complete the Toronto migration now that the residency
review has cleared it.
