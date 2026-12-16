# ADR-003: Docker Compose local runtime

- Status: accepted
- Date: 2026-08-23

## Decision

Use Python 3.14 in a Docker Compose stack with Postgres 16. Persist the database
and evidence output in named volumes.

## Consequences

The stack is reproducible locally, but named volumes are not backups. Production
requires managed backup, restore testing, secret management, and hardening.
