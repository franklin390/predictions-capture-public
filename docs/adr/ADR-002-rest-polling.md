# ADR-002: REST polling rather than streaming

- Status: accepted
- Date: 2026-08-23

## Decision

Use public REST polling for capture; do not add WebSocket or FIX clients.

## Consequences

The system is simpler and sufficient for timestamped compliance evidence, but
does not aim for sub-second market state. Poll frequency is an operator choice.
