# Q3 Engineering Narrative

This quarter the engineering org focused on getting the Orion platform ready for launch. The
headline decisions are summarized below.

## Hosting region: Dublin → Helsinki

Orion **previously planned to launch in the Dublin region**. That was the assumption carried
through the first half of the year. **As of this quarter, the decision changed: Orion's primary
hosting region is now Helsinki.** The driver was latency for our Nordic customer segment, whose
round-trip times to Dublin were consistently above target. Helsinki brings those customers inside
the latency budget.

This supersedes the earlier Dublin plan. Any document still referencing Dublin as the Orion region
is out of date.

## Ownership

Dana Okafor continues to lead Orion. Marcus Bell took ownership of the deployment pipeline this
quarter, which unblocked the regional migration work.

## Data partnerships

The Northwind Analytics integration moved from "proposed" to "committed" — Northwind will supply
the analytics event stream that powers the Orion dashboards once the Helsinki endpoint is live.

## Looking ahead

Next quarter's focus is post-launch reliability: tightening the `ORI-4xx` error budget and
formalizing the on-call rotation.
