# Orion — Project Summary

**Project:** Orion
**Owner:** Dana Okafor
**Status:** Pre-launch

## Overview

Orion is the customer-facing real-time recommendations platform. It is owned by Dana Okafor,
who leads the engineering team responsible for its design, deployment, and operation.

## Architecture

Orion depends on the **Aurora** datastore as its system of record — all primary entity records
(customers, sessions, recommendation state) are persisted in Aurora. The recommendation compute
layer reads from Aurora and writes derived scores back to it.

Analytics events that drive the Orion dashboards are supplied by **Northwind Analytics**, an
external data partner whose event stream feeds the platform's reporting layer.

## Team

- **Dana Okafor** — project lead and owner
- **Marcus Bell** — owns the Orion deployment pipeline

## Hosting

Orion's primary hosting region is being finalized during Q3 planning (see the standup notes and
the quarterly narrative for the current decision).
