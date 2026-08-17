# Helios — Project Summary

**Project:** Helios
**Owner:** Yusuf Adeyemi
**Status:** Pre-launch

## Overview

Helios is the internal billing-reconciliation platform. It is owned by Yusuf Adeyemi, who leads the
engineering team responsible for its design, deployment, and operation.

## Architecture

Helios depends on the **DynamoDB** datastore as its system of record — all primary entity records
(invoices, settlement runs, reconciliation state) are persisted in DynamoDB. The reconciliation
compute layer reads from DynamoDB and writes balanced ledgers back to it.

Shipment and fulfillment events that Helios reconciles against are supplied by **Brightwater
Logistics**, an external delivery partner whose event feed lets Helios match invoices to physical
movements.

## Team

- **Yusuf Adeyemi** — project lead and owner
- **Marcus Bell** — owns the Helios deployment pipeline

## Hosting

Helios's primary hosting region is being finalized during Q3 planning (see the standup notes and the
quarterly narrative for the current decision).
