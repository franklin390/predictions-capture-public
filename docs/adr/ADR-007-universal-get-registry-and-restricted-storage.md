# ADR-007: Registry-driven universal GET capture and restricted storage

## Status

Accepted — 2026-08-24. Supersedes the capture-policy portion of ADR-006.

## Context

The initial registry allowed only unauthenticated market-data reads. The
approved scope now includes every documented `GET`, including authenticated
financial observations and publicly exposed social/identity data. Treating all
of those as ordinary raw data would expose restricted payloads to dashboard and
general BI readers.

## Decision

All documented operations remain in `operations.endpoint_registry`. Every
semantically read-only `GET` receives a `captured` decision; mutating and
unknown-method operations remain inventory-only. The registry additionally
records the data classification and execution scope. Public reads are persisted
in `raw.endpoint_responses`; restricted reads are persisted in an equivalent
append-only `restricted_raw.endpoint_responses` envelope.

Collection is registry-driven but not optimistic: an operation is executable
only when its parameter/pagination strategy is known. Missing credentials or a
missing strategy produce a visible disabled/revisit state. The scheduler never
uses an HTTP method other than `GET`.

## Consequences

- Contract coverage and execution coverage become independently measurable.
- Public and restricted data retain equivalent provenance, hash and schema-drift
  protections without granting broad read access to restricted payloads.
- A generic endpoint cannot be scheduled until its discovery/fan-out contract
  is explicit and tested.
