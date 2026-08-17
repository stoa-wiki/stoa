# Atlas — Project Summary

**Project:** Atlas
**Owner:** Tomas Eklund
**Status:** Pre-launch

## Overview

Atlas is the internal asset-tracking platform. It is owned by Tomas Eklund, who leads the engineering
team responsible for its design, deployment, and operation.

## Architecture

Atlas depends on the **Cassandra** datastore as its system of record — all primary entity records
(assets, location history, custody state) are persisted in Cassandra. The tracking compute layer
reads from Cassandra and writes updated custody records back to it.

Location and sensor events that Atlas tracks are supplied by **Driftwood Signals**, an external
sensor-network partner whose event stream feeds the platform's tracking layer.

## Team

- **Tomas Eklund** — project lead and owner
- **Marcus Bell** — owns the Atlas deployment pipeline

## Hosting

Atlas's primary hosting region is being finalized during Q3 planning (see the standup notes and the
quarterly narrative for the current decision).
