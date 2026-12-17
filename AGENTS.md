# Agent guide

Read `README.md` and `docs/project-context.md` before changing the project.
Treat `docs/endpoint-manifest.md` as the source of truth for captured
endpoints; update it and run the coverage checker when changing the Kalshi
client surface. Preserve the append-only model: detection, evidence and API
consume captured data and do not re-query market APIs.

Do not add trading, payments, custody, consumer market features, WebSocket,
FIX or mutating API calls. Restricted reads must remain gated and isolated.
Add or update tests for behavior changes. The preferred validation is
`docker compose run --rm app python -m pytest -q`. Record durable architectural
decisions in `docs/adr/` and user-visible changes in `CHANGELOG.md`. Keep
credentials in `.env` and never commit secrets or generated evidence.

Analysing the captured data, rather than changing the project, is a different
job: follow `docs/agent-data-guide.md`. Use the read-only `_bi` database roles
only, never read `.env`, and say which days of data support every statement.
