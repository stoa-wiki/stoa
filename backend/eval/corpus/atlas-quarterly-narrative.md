# Q3 Engineering Narrative — Atlas

This quarter the team focused on getting the Atlas asset-tracking platform ready for launch. The
headline decisions are summarized below.

## Hosting region: Nairobi → Cape Town

Atlas **previously planned to launch in the Nairobi region**. That was the working assumption through
the first half of the year. **As of this quarter, the decision changed: Atlas's primary hosting region
is now Cape Town.** The driver was the existing infrastructure footprint in Cape Town, which made it
the cheaper and faster path to launch.

This supersedes the earlier Nairobi plan. Any document still referencing Nairobi as the Atlas region
is out of date.

## Ownership

Tomas Eklund continues to lead Atlas. Marcus Bell took ownership of the deployment pipeline this
quarter, which unblocked the regional migration work.

## Data partnerships

The Driftwood Signals integration moved from "proposed" to "committed" — Driftwood will supply the
sensor event stream that keeps Atlas's custody records current once the Cape Town endpoint is live.

## Looking ahead

Next quarter's focus is tuning the `ATL-9xx` handling so sensor-desync freezes are less aggressive,
and formalizing the on-call rotation.
