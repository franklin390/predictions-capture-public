# ADR-004: Two logical source databases in one predictions PostgreSQL instance

## Status

Accepted — 2026-08-24.

## Decision

The single PostgreSQL instance named `predictions` hosts two real PostgreSQL
databases: `kalshi` and `polymarket`. Each database owns the same layer
schemas: `raw`, `operations`, `compliance`, `analytics`, and `reference_data`.

Tables are plural and source-neutral inside their owning database. For example,
the Polymarket CLOB book landing table is `raw.clob_books`, not
`polymarket_clob_book_raw`.

## Consequences

- Raw payloads and operational history never share a table across sources.
- The executive API composes source-local analytics through two read-only
  connections; it does not run cross-database raw queries.
- Direct cross-source SQL is intentionally deferred. If BI later requires it,
  a separate reporting database or FDW must be approved explicitly.
- Development uses a disposable Docker volume; the bootstrap creates both
  databases only when that volume is new.
