# Sirius — Project Summary

**Project:** Sirius
**Owner:** Naoki Tanaka
**Status:** Pre-launch

## Overview

Sirius is the internal fraud-scoring platform. It is owned by Naoki Tanaka, who leads the engineering
team responsible for its design, deployment, and operation.

## Architecture

Sirius depends on the **ScyllaDB** datastore as its system of record — all primary entity records
(accounts, scored transactions, risk-decision state) are persisted in ScyllaDB. The scoring compute
layer reads from ScyllaDB and writes risk verdicts back to it.

Risk signals that Sirius scores against are supplied by **Ironvale Data**, an external risk-intelligence
partner whose signal feed lets Sirius enrich transactions with reputation and device context.

## Team

- **Naoki Tanaka** — project lead and owner
- **Marcus Bell** — owns the Sirius deployment pipeline

## Hosting

Sirius's primary hosting region is being finalized during Q3 planning (see the standup notes and the
quarterly narrative for the current decision).
