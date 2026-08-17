# Q3 Engineering Narrative — Sirius

This quarter the team focused on getting the Sirius fraud-scoring platform ready for launch. The
headline decisions are summarized below.

## Hosting region: São Paulo → Toronto

Sirius **previously planned to launch in the São Paulo region**. That was the working assumption
through the first half of the year. **As of this quarter, the decision changed: Sirius's primary
hosting region is now Toronto.** The driver was the data-residency review for North American card
traffic, which favored Toronto.

This supersedes the earlier São Paulo plan. Any document still referencing São Paulo as the Sirius
region is out of date.

## Ownership

Naoki Tanaka continues to lead Sirius. Marcus Bell took ownership of the deployment pipeline this
quarter, which unblocked the regional migration work.

## Data partnerships

The Ironvale Data integration moved from "proposed" to "committed" — Ironvale will supply the
risk-signal feed that Sirius enriches transactions against once the Toronto endpoint is live.

## Looking ahead

Next quarter's focus is tightening the `SIR-6xx` error budget so signal-feed-stale verdicts are less
frequent, and rolling out the **TalonScore** adaptive-thresholding module into the scoring path so the
decline threshold tunes itself to recent fraud patterns.
