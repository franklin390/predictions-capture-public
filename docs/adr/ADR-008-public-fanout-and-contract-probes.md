# ADR-008: Versioned public fan-out and upstream-contract probes

## Status

Accepted — 2026-08-24.

## Context

The public REST surfaces contain paths whose values must come from another
captured response: Kalshi event, market and milestone IDs, and Polymarket
Gamma IDs and CLOB token IDs. Catalogue responses evolve and can embed related
objects. A recursive extractor can accidentally pass a valid value to the
wrong endpoint. Separately, a provider can document a public GET yet reject
the documented query at runtime. Retrying every generated child task would
make an upstream contradiction starve independent capture.

## Decision

Fan-out policies are versioned with the collector code. They extract values
only from the immediate catalogue records (a bare list or documented `data`
envelope), preserve all parent and child HTTP responses in the append-only raw
envelope, and use the newest unexpanded parent snapshot for a coverage pass.
Older raw snapshots are never deleted.

Finite query policies are explicit and documented in code: seven-day hourly
candles, a maximum of 100 Kalshi milestones per live-data batch, `miami` as
the Kalshi OpenAPI's documented weather-city seed with a 24-hour window, and
small URL-safe CLOB GET batches. The scheduler prioritizes one pending task
per uncovered route, but never overrides an existing failure backoff.

When a source-derived request receives a documented-contract contradiction
(currently a Kalshi live-event 404 or a Polymarket CLOB batch 400), the full
response is kept and sibling tasks for that exact endpoint are disabled. The
failing task remains as a bounded periodic probe. A later, newly discovered
resource can create a new probe; a contract or policy revision is separately
visible in the registry and contract-change ledger.

## Consequences

- Runtime coverage means a stored `2xx` raw response under the stable endpoint
  template, not merely a route listed in the registry.
- The queue remains useful even when an upstream implementation lags or
  contradicts its published documentation.
- A source field change reduces discovered child tasks visibly instead of
  silently constructing IDs from titles, slugs or nested related objects.
- This decision authorizes no new endpoint category, credentials, WebSocket,
  or mutating request.
