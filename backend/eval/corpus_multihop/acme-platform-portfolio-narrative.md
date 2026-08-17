# acme Platform Org — Q3 Portfolio Narrative

This is the org-level narrative for the acme platform portfolio at the close of Q3. It is the
single document that holds the whole portfolio in one frame: who leads what, how the projects relate,
and the cross-cutting themes. It deliberately stays at the *people-and-relationships* altitude — the
technical specifics (datastores, regions, error codes) live in each project's spec, and this narrative
points to them rather than restating them.

## The portfolio at a glance

acme runs five platform projects. They are independent services with independent on-call, but they
share deploy tooling and a common architectural vocabulary (every project namespaces its errors,
declares a single system-of-record datastore, names one external data vendor, and pins a primary
hosting region). The five:

- **Orion** — the customer-facing real-time recommendations platform. **Orion is led by Dana
  Okafor**, who owns its design, deployment posture, and operation. Orion is the most
  latency-sensitive service in the portfolio.
- **Helios** — the billing-reconciliation and settlement platform. It is the only service with a
  direct *financial* correctness blast radius, which is why it pioneered the amber-tier rollback
  policy.
- **Vega** — the notifications platform. **Vega is led by Yusuf Demir.** It is the simplest of the
  five operationally, and the only one that stayed deliberately single-region this quarter.
- **Atlas** — the asset-tracking and custody platform. Its defining hard problem is custody
  correctness — being authoritative about who holds a physical asset at any instant.
- **Sirius** — the fraud-scoring platform. **Sirius is led by Naoki Tanaka.** It is the most
  compliance-constrained service, because fraud scoring is governed by data-residency rules on card
  traffic.

## The cross-cutting theme: tiering discipline

The thread that ran through every project this quarter was **tiering discipline** — being rigorous
about which external feeds are on the hot path versus reporting-tier, because that distinction governs
on-call severity. The pattern that emerged across the portfolio:

- Some vendor feeds are **hot-path**: the service's correctness depends on them in real time. Helios's
  logistics feed and Atlas's sensor feed and Sirius's risk-signal feed are all hot-path — when they
  degrade, the service's *output* degrades immediately (parked settlements, frozen custody, low-
  confidence verdicts).
- Other vendor feeds are **reporting-tier**: they power dashboards, not decisions. Orion's analytics
  feed and Vega's delivery-health feed are both reporting-tier — when they degrade, you lose dashboard
  freshness, not correctness.

The org-wide rule we landed on: **a reporting-tier feed outage is never a page-out.** Several teams
had been paging humans at 3am for what were really next-business-day dashboard issues. Fixing the
tiering fixed the on-call noise.

## Shared deploy ownership

A quiet but important consolidation this quarter: **deployment-pipeline ownership for several
platforms converged on a single owner to unify the deploy tooling.** Rather than each team
hand-rolling its own pipeline, the deploy hat moved to one person across multiple platforms, which is
why a single deploy-tooling improvement now benefits several services at once. The per-project specs
and standups name the pipeline owner for each service; the portfolio-level point is simply that the
consolidation happened and it paid off in tooling reuse.

## What changed, what held

Two projects moved their primary region this quarter on the strength of a data-residency review; two
others held their region steady; one stayed deliberately single-region. The details — which region,
which driver, what was superseded — are in each project's spec and quarterly narrative, and the
reader should go there rather than trust a portfolio-level summary that will age badly. The honest
portfolio-level statement is: *region decisions this quarter were driven by data-residency reviews,
not by latency or cost, except for the one recommendations workload where latency was the driver.*

## What this narrative deliberately omits

To keep one home per fact, this document does **not** state any project's datastore, hosting region,
error-code family, or vendor commercial terms. Those have authoritative homes (the specs, the vendor
threads) and restating them here would create a second, drift-prone copy. If you need Orion's
datastore, read the Orion spec; if you need who leads Atlas, this narrative doesn't say — read the
Atlas materials. This narrative's job is the portfolio shape and the cross-cutting themes, nothing
more.

## How the projects differ in posture

It is worth recording how differently the five projects are *postured*, because a reader who knows only
that they "share a vocabulary" will wrongly assume they're interchangeable. They are not. Orion is a
*latency* shop — every decision bends toward serving recommendations fast and fresh, and it is the one
project where a region move was driven by latency rather than residency. Helios is a *correctness*
shop — it is the only service with a financial blast radius, which is why it alone runs the automatic
amber-tier rollback policy that the other teams considered too aggressive for their risk profile.
Sirius is a *compliance* shop — its dominant constraint is data residency on card traffic, which is
why its region decision was a compliance call and why it is the most regulated of the five. Atlas is a
*custody-correctness* shop — its hard problem is being authoritative about physical-asset ownership in
real time, which has no analogue in the other four. Vega is the *operational-simplicity* shop — it
deliberately stayed single-region and resisted scope creep, on the reasoning that a notifications
workload doesn't carry the residency or latency pressure that justifies complexity elsewhere.

These postures explain why a one-size-fits-all platform policy keeps failing in this org: a mechanism
that's obviously right for Helios (auto-rollback on rising error rate) is overkill for Vega, and a
constraint that dominates Sirius (residency) is irrelevant to Orion's region choice. The portfolio is
strongest when each project is allowed its own posture and only the genuinely-shared concerns (deploy
tooling, tiering discipline, the common error/datastore/region/vendor vocabulary) are unified.

## The leadership map, and why it matters

Three of the five project leads are worth naming at the portfolio level because cross-project
coordination routes through them: Dana Okafor leads Orion, Yusuf Demir leads Vega, and Naoki Tanaka
leads Sirius. (The Helios and Atlas leads are named in their respective project materials.) When a
cross-cutting decision lands — like the tiering rule or the deploy consolidation — these are the
people who carry it into their projects. The deploy-tooling consolidation in particular only worked
because the leads agreed to give up bespoke per-project pipelines in exchange for shared tooling, which
is a real act of trust: you're betting that the shared owner won't let your deploys regress. That bet
paid off this quarter, but it's worth recording that it *was* a bet, not a foregone conclusion.

## Looking ahead

Next quarter the portfolio's shared priorities are: finish the region migrations cleanly, hold the
tiering discipline so the on-call noise stays down, and keep pushing deploy-tooling reuse now that
ownership is consolidated. Project-specific roadmaps (QuillEngine for Helios, TalonScore for Sirius,
the read-path projection for Orion, the circuit breaker for Vega) live in the project narratives.
