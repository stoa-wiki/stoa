# Vega — Project Summary

**Project:** Vega
**Owner:** Lena Vasquez
**Status:** Pre-launch

## Overview

Vega is the customer-facing notifications platform. It is owned by Lena Vasquez, who leads the
engineering team responsible for its design, deployment, and operation.

## Architecture

Vega depends on the **CockroachDB** datastore as its system of record — all primary entity records
(subscriptions, delivery receipts, notification state) are persisted in CockroachDB. The delivery
compute layer reads from CockroachDB and writes delivery outcomes back to it.

Telemetry that drives Vega's delivery-health dashboards is supplied by **Stonebridge Telemetry**, an
external observability partner whose metrics stream feeds the platform's reporting layer.

## Team

- **Lena Vasquez** — project lead and owner
- **Marcus Bell** — owns the Vega deployment pipeline

## Hosting

Vega's primary hosting region is being finalized during Q3 planning (see the standup notes and the
quarterly narrative for the current decision).
