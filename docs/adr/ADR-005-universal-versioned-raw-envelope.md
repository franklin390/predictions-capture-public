# ADR-005: Universal versioned raw response envelope

## Status

Accepted — 2026-08-24.

## Context

Resource-specific JSONB tables cannot safely represent every present or future
public API response. An upstream endpoint can add fields, alter envelopes, or
return a non-JSON media type without warning. The project must preserve the
original response before a source-specific adapter or BI projection is updated.

## Decision

Each logical source database has `raw.endpoint_responses`, an append-only
envelope containing the canonical non-secret request, allowed response metadata,
exact body bytes, optional parsed JSONB, payload and request hashes, structural
fingerprint, observed/stored timestamps, execution lineage, contract version
and quarantine state. Resource-specific raw tables remain projections for
current downstream readers; they are never the sole preserved copy.

`operations.contract_snapshots` and `operations.contract_changes` retain the
documentation/probe baseline and normalized change events. A changed response
is preserved and may be quarantined; it is not discarded because a projection
cannot yet understand it.

## Consequences

- A contract change cannot silently lose raw source data.
- Non-JSON responses require no schema change to be retained.
- Storage volume grows faster; retention and partitioning are measured before
  tuning, while raw source evidence stays append-only.
- All new database columns must have PostgreSQL comments; the bootstrap exposes
  `operations.undocumented_columns()` for CI acceptance checks.
