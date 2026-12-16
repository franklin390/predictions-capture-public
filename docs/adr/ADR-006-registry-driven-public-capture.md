# ADR-006: Registry-driven public REST capture

## Status

Superseded in its capture-policy portion by ADR-007 — 2026-08-24.

## Context

Both upstream APIs change independently. A hand-maintained list of calls can
silently stop reflecting their documented surface. The original decision
limited execution to unauthenticated public market-data reads; the current
policy also inventories restricted read-only GETs, which are disabled by default.

## Decision

The contract synchronizers inventory every documented operation and assign a
capture decision. The durable queue owns idempotency, leases, retry state,
cadence, and pagination checkpoints. Gamma catalogue responses provide IDs and
ERC-1155 CLOB token IDs for fan-out; the raw response is persisted before
extraction.

ADR-007 now governs which read-only GET operations are eligible, their
restricted storage and their execution readiness. This ADR remains useful for
the queue and fan-out mechanics.

Documentation changes are recorded in `operations.contract_changes` and are
served from local storage through the dashboard's contract watch. The dashboard
never calls an upstream API.

## Consequences

- Restarted workers resume a bounded page walk instead of beginning again.
- Changes can be triaged before a new operation is executed.
- Queue mechanics preserve append-only capture and do not add a mutating HTTP
  capability.
- Parameters and identifiers remain explicit task prerequisites, never guessed.
