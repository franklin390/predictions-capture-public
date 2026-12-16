# ADR-009: Projection ledger and detection provenance

## Status

Accepted.

## Decision

Project each successful JSON response under a per-response ledger entry,
committed atomically with its projected rows. Serialize projectors per database
with a row lock. An increasing response ID is not a commit-order guarantee;
the legacy checkpoint remains an operational high-water indicator only.
Preserve the envelope observation time in new projections and use it when
selecting the latest snapshot.

Record a `no-match` detection when a previously or newly inspected snapshot
does not match. Current-result queries select the latest state before filtering.
Evidence references the exact snapshot used by its detection, while the first
and latest observed snapshots remain separately identified for context.
Portable evidence filenames include the market identity and package digest.

Restrict the application role to SELECT and INSERT on raw schemas. Database
owners and administrators remain able to change data; this is not a substitute
for independent backups or a trusted external integrity reference.

## Upgrade

Existing databases must apply migration 005 as an administrative role, once per
source database. It starts an empty projection ledger and intentionally
replays retained responses because the old checkpoint cannot identify rows
skipped by out-of-order commits. This can duplicate existing projections.
Old projections may have projection-time observation timestamps and cannot be
reliably reconciled with source responses in place. For reliable latest-state
analysis after upgrading existing data, preserve a backup, rebuild in a fresh
database from preserved responses, and rerun detection. Do not discard original
databases or evidence packages until the reconstruction is verified.
