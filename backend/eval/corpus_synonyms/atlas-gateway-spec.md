# Atlas Gateway — Service Specification

> Authoritative service spec for the payments platform's public ingress. Defines identity, settlement,
> ownership, and error semantics. This spec is the reference of record for on-call.

## Identity

Atlas Gateway is the payments platform's public ingress service. Atlas Gateway terminates client TLS,
authenticates merchant API keys, and routes authorization requests to the downstream processors. It
sustains a steady-state throughput of 12,000 transactions per second and enforces exactly-once
semantics using per-request idempotency keys.

## Settlement — the Ledger Reconciler

The Ledger Reconciler is the batch component that closes the books each day. The Ledger Reconciler runs
nightly at 02:00 UTC, reads the day's captured authorizations, and writes a signed settlement file per
merchant. A skipped or partial run must be re-driven manually before the next business day, because
downstream payout jobs assume a complete settlement file.

## Ownership and on-call

Marcus Feldt owns the Atlas Gateway runbook and is the escalation owner for any SEV affecting
authorization traffic. Marcus Feldt maintains the incident playbook and approves all production
configuration changes.

## Error semantics

Authorization failures surface under the `ATL-5xx` family. An `ATL-503` specifically means the gateway
shed load because a downstream processor pool was saturated; callers must back off and retry with the
same idempotency key. A sustained `ATL-503` rate above budget is a pageable event.
