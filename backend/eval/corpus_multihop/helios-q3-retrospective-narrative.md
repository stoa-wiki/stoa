# Helios — Q3 Engineering Retrospective

This is the Q3 retrospective for the Helios billing-reconciliation platform. It covers what shipped,
what broke, the decisions we made under pressure, and where we're pointed next quarter. It is written
as a narrative on purpose — the terse facts live in the spec; this is the *why*.

## The quarter in one paragraph

Q3 was the quarter Helios stopped treating reconciliation as a best-effort batch job and started
treating it as a correctness-critical financial process. The triggering event was a settlement run
that shed rows under load and produced a billing window that didn't balance. Nobody lost money, but it
was close, and it reframed how the whole team thinks about the `HEL-5xx` error family: a parked run is
an inconvenience, but a shed row is a correctness incident. Everything below follows from that
reframe.

## The amber-tier rollback policy

The biggest process change this quarter was introducing **the amber-tier rollback policy** for Helios
deployments. Here is the policy in one sentence:
*a deploy that pushes the `HEL-5xx` error rate past the amber threshold is automatically rolled back to the last known-good build, without a human in the loop.*
It sits between two existing tiers — the green tier, where error rates are nominal and the
deploy proceeds, and the red tier, where the system is already in an incident and deploys are frozen
entirely. The amber tier is the in-between: error rates are climbing but haven't hit incident levels,
and rather than wait for a human to notice, the pipeline rolls back on its own. This policy is unique
to Helios's release pipeline; the other platforms in the org haven't adopted it, partly because
Helios is the one with a *financial* correctness blast radius, so an automatic rollback is worth the
occasional false trip.

The amber-tier policy directly addresses the shed-rows incident: if a deploy starts pushing `HEL-507`
ledger-capacity-exceeded errors, the error rate crosses amber and the deploy reverts before a full
billing window settles against the bad build.

## The QuillEngine rollout

The headline *feature* work for next quarter is **QuillEngine**, a ledger-balancing module being
rolled into Helios's reconciliation path. QuillEngine pre-balances ledger entries before the
settlement run writes them, which means a run is far less likely to discover an imbalance mid-write
and far less likely to exceed the per-run row cap that trips `HEL-507`. In other words, QuillEngine
attacks the same shed-rows failure mode from the *front* — it makes runs smaller and pre-balanced —
while the amber-tier policy guards it from the *back*. QuillEngine is rolling into the reconciliation
path next quarter; it is a Helios-internal module, not a vendor product.

## The Brightwater dependency, reconsidered

Q3 also forced us to be honest about the Brightwater Logistics feed. Brightwater supplies the shipment
event record that Helios reconciles against, and it is squarely on the reconciliation path — when
Brightwater is slow, runs park with `HEL-503`; when Brightwater is wrong, settlements are wrong. For
most of the year we treated Brightwater as a reliable given. After the shed-rows incident we went back
and renegotiated the relationship to add an *accuracy* SLA on top of the uptime SLA, because we
realized our biggest correctness risk wasn't Helios's own code — it was reconciling faithfully against
a wrong upstream event. The vendor thread covers the commercial detail; the lesson for the
retrospective is that a feed on the correctness path needs a correctness SLA, not just an uptime one.

## What we explicitly did not do

We did not move regions. Helios stays in Frankfurt — that decision held through the quarter and there
was no pressure to revisit it. We also did not adopt a per-tenant settlement budget; that was floated
and deferred, because the team judged it premature before QuillEngine lands.

## How the team's thinking changed

The deeper retrospective lesson is cultural, not technical. For most of the year the team carried an
implicit assumption that reconciliation was a throughput problem — get more windows settled per hour.
The shed-rows near-miss flipped that to a correctness problem — never settle a window wrong, even if
it means settling slower. That single reframe explains every decision in this document: the amber-tier
rollback (correctness over deploy velocity), the Brightwater accuracy SLA (correctness over a simpler
contract), QuillEngine (correctness designed in at the front), and the explicit choice to treat
`HEL-507` as a defect rather than an acceptable shedding mode. When you read these as four separate
initiatives they look scattered; read as one reframe they are obviously the same move.

We also got more disciplined about the difference between the two `HEL-5xx` codes, which the team had
been treating as interchangeable "the run didn't finish" signals. They are not interchangeable. A
`HEL-503` is a *latency* event — the run parked because an upstream (usually Brightwater) was slow, and
the standard recovery is a safe idempotent replay. A `HEL-507` is a *correctness* event — the run shed
rows because it exceeded the per-run cap, and the recovery is to re-plan a smaller run, never to blindly
replay. Conflating them led to at least one incident where an operator replayed a `HEL-507` run as if
it were a `HEL-503`, which is exactly the wrong move. The runbook now spells out the distinction in
bold, and the amber-tier policy keys specifically on the `HEL-5xx` *rate* crossing the amber threshold
so a rising tide of either code triggers the safety net.

## The deploy-tooling consolidation, from Helios's seat

Q3 was also the quarter deployment-pipeline ownership consolidated across several platforms onto a
single owner. From Helios's seat this was a clear win: the amber-tier rollback policy is a
pipeline-level mechanism, and having one owner for the deploy tooling meant the policy could be built
once in the shared pipeline rather than hand-rolled per service. Helios is still the only platform that
has *opted into* the automatic rollback — the financial blast radius justifies the occasional false
trip — but the mechanism living in shared tooling means another platform could adopt it later without
rebuilding it. That is the quiet dividend of the consolidation: safety mechanisms become reusable.

## Risks carried into next quarter

Two open risks. First, QuillEngine is unproven in production — it changes the settlement internals, and
a bug there is a correctness bug by definition, so it ships behind a flag with the amber-tier policy
watching it closely. Second, the Brightwater accuracy SLA is contractual, not yet technical — we have
a commitment on paper but not yet the monitoring to *detect* an accuracy violation in real time, which
is itself next quarter's reliability work. An accuracy SLA you can't measure is a promise, not a
control.

## Next quarter

Three things, in priority order: ship QuillEngine into the reconciliation path; tighten the `HEL-507`
budget so row-shedding becomes a defect class we design out rather than tolerate; and finish the
Brightwater accuracy-SLA contract and build the monitoring to enforce it. The amber-tier policy stays
as the safety net under all of it.
