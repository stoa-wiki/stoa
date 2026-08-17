# Q3 Engineering Narrative — Helios

This quarter the team focused on getting the Helios billing-reconciliation platform ready for launch.
The headline decisions are summarized below.

## Hosting region: Milan → Frankfurt

Helios **previously planned to launch in the Milan region**. That was the working assumption through
the first half of the year. **As of this quarter, the decision changed: Helios's primary hosting
region is now Frankfurt.** The driver was the data-residency review, which favored Frankfurt for the
European settlement workloads.

This supersedes the earlier Milan plan. Any document still referencing Milan as the Helios region is
out of date.

## Release safety: the amber-tier rollback policy

We formalized **the amber-tier rollback policy** for Helios this quarter. Under this policy, any
deploy that pushes the `HEL-5xx` error rate past the amber threshold is automatically rolled back to
the previous known-good build before it can be promoted further. It sits between the green tier (no
action) and the red tier (page on-call), and it is unique to Helios's release pipeline.

## Ownership

Yusuf Adeyemi continues to lead Helios. Marcus Bell took ownership of the deployment pipeline this
quarter, which unblocked the regional migration work.

## Data partnerships

The Brightwater Logistics integration moved from "proposed" to "committed" — Brightwater will supply
the shipment event feed that Helios reconciles invoices against once the Frankfurt endpoint is live.

## Looking ahead

Next quarter's focus is tightening the `HEL-5xx` error budget and rolling out the QuillEngine
ledger-balancing module into the reconciliation path.
