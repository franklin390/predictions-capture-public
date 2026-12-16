# ADR-010: Serialized detection and projection dispositions

## Status

Accepted.

## Decision

Only one full detection pass may run per source database at a time. A
session-level PostgreSQL advisory lock spans the pass, including its
autocommitted writes; losing the connection releases the lock. A later pass
therefore cannot finish ahead of an earlier pass on an older snapshot.
Capture remains independent: classifications describe the most recent
completed detection pass and can lag newly captured data.

The projection ledger records `projected`, `unsupported` or `legacy` and the
mapping version. Responses without a mapping or producing no records (including
valid empty responses) are marked unsupported and reconsidered whenever
`PROJECTION_VERSION` is incremented. Already projected responses are not
replayed. Legacy ledger rows are evaluated against the frozen pre-disposition
mapping to avoid duplicating previous projections while retaining unsupported
responses for future mappings. Changes to endpoint mappings must increment
`PROJECTION_VERSION`; changes to the frozen legacy mapping are prohibited.

## Upgrade

New databases create this schema during initialization. Existing databases
require migration 006 after 005, once for each source database. The migration
is idempotent. For installations predating 005, see the separately tested
[public-data reconstruction procedure](../reconstrucao.md); copying source
responses to an empty database avoids mixing old and rebuilt projections.
