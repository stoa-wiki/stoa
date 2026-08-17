# Q3 Engineering Narrative — Vega

This quarter the team focused on getting the Vega notifications platform ready for launch. The
headline decisions are summarized below.

## Hosting region: Singapore → Sydney

Vega **previously planned to launch in the Singapore region**. That was the assumption carried through
the first half of the year. **As of this quarter, the decision changed: Vega's primary hosting region
is now Sydney.** The driver was latency for our Australia and New Zealand customer segment, whose
round-trip times to Singapore were consistently above target.

This supersedes the earlier Singapore plan. Any document still referencing Singapore as the Vega
region is out of date.

## Ownership

Lena Vasquez continues to lead Vega. Marcus Bell took ownership of the deployment pipeline this
quarter, which unblocked the regional migration work.

## Data partnerships

The Stonebridge Telemetry integration moved from "proposed" to "committed" — Stonebridge will supply
the delivery-health metrics stream that powers the Vega dashboards once the Sydney endpoint is live.

## Looking ahead

Next quarter's focus is tightening the `VEG-2xx` reporting so benign "delivered, no receipt" outcomes
stop inflating the delivery dashboards, and formalizing the on-call rotation.
