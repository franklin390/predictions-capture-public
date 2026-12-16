# ADR-001: Python, Postgres, and append-only raw JSONB

- Status: accepted
- Date: 2026-08-23

## Decision

Use Python for I/O-bound ingestion, Postgres for storage, and append-only raw
JSONB snapshots as the bronze layer. Derived detection and evidence records
reference those snapshots.

## Consequences

API-schema evolution does not discard fields. Storage grows with polling
frequency, so retention/aggregation becomes a later operational decision.
