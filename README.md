# Predictions Capture

Predictions Capture is an experimental data observatory for the Kalshi and
Polymarket APIs. It collects responses from read-only HTTP endpoints, preserves
them in PostgreSQL, and provides tools to explore the data, flag configured
terms, and create packages for later review.

The project does not place orders, move funds, or provide a trading platform.
Its classifications use simple rules and require human review; they are not
legal determinations.

## How it works

```text
Read-only APIs → preserved responses → projections → detection → evidence
                         ↓                              ↓
                    PostgreSQL                 local API and dashboard
```

- **Capture:** The scheduler runs bounded tasks with pagination and persistent
  checkpoints. The inventory distinguishes documented endpoints from those
  ready to run and those that have returned successful responses.
- **Preservation:** `raw.endpoint_responses` stores the response body,
  metadata, status, timestamps, and a hash. Valid JSON is also stored as JSONB.
- **Projection:** Compatible records populate domain tables such as
  `raw.markets` and `raw.events` without replacing the preserved response.
- **Detection:** `jurisdictions.yaml` contains example entities and categories.
  Matches are candidates for review, not proof of wrongdoing.
- **Evidence:** A separate process creates packages from local data. A hash can
  help detect changes when compared with a trusted reference; it does not
  establish authorship, truth, an independent timestamp, or legal validity.

Kalshi and Polymarket have separate logical databases, `kalshi` and
`polymarket`. Financial, account, profile, and identity reads are restricted
and disabled by default. If enabled by an authorized operator, their data is
stored in `restricted_raw`, which the standard BI roles cannot access. These
reads require appropriate governance. Detection, evidence generation, and the
dashboard use locally captured data.

## Getting started with Docker

You need Docker, Docker Compose, and a copy of this repository. From the project
directory, copy the example environment file:

```bash
cp .env.example .env
```

In PowerShell, use `Copy-Item .env.example .env` instead.

Before starting the services for the first time, edit `.env` and replace the
five example database passwords with your own. Use long, random alphanumeric
passwords; replace each password placeholder consistently, including where it
appears in a database URL. These passwords are used when the database volume is
first initialized. Leave `RESTRICTED_CAPTURE_ENABLED` disabled to capture public
data only. Public capture does not require API credentials.

Start the services and check their status:

```bash
docker compose up --build -d
docker compose ps
docker compose logs -f scheduler
```

Press `Ctrl+C` to stop following the logs; the services will keep running. Open
the dashboard at [http://127.0.0.1:8000](http://127.0.0.1:8000). The scheduler
captures and projects data in bounded cycles. Results can take time to appear
and may be empty or incomplete because of network conditions, provider
availability, or endpoint requirements. By default, the API and database are
exposed only on the local host.

The collector builds a history from what it observes while running; a fresh
installation does not include the historical data used in the articles. Capture
can have gaps, and an endpoint's presence in the inventory does not guarantee
that it has been successfully captured.

Once data has been captured, you can run projection, detection, and evidence
generation explicitly:

```bash
docker compose run --rm app python run_projection.py
docker compose run --rm app python run_detection.py --jurisdiction BR
docker compose run --rm app python run_evidence.py --out-dir /app/evidence
```

The scheduler also runs projection. Detection may find no matches, in which
case evidence generation may produce no packages. The evidence volume is shared
by the application containers. To list generated files:

```bash
docker compose run --rm app python -c "from pathlib import Path; [print(p) for p in Path('/app/evidence').rglob('*') if p.is_file()]"
```

Do not share or commit `.env` or generated evidence packages. To stop the
services while keeping their volumes, run `docker compose down`. Adding `-v`
deletes the volumes and their data.

If you are upgrading an existing installation, review the [separate-database
rebuild guide](docs/reconstrucao.md) (in Portuguese) and migrations 005 and 006.
Reprocessing the old volume can duplicate projections; preserve the source
until you have validated the destination.

## Exploring the data

Connect to a source database using its read-only BI role:

```bash
docker compose exec db psql -U kalshi_bi -d kalshi
```

For Polymarket, use `-U polymarket_bi -d polymarket`. To see the successful
responses actually stored in that database, run:

```sql
SELECT endpoint_key, count(*) AS responses_2xx, max(_stored_at) AS last_stored_at
FROM raw.endpoint_responses
WHERE http_status BETWEEN 200 AND 299
GROUP BY endpoint_key
ORDER BY responses_2xx DESC;
```

This counts HTTP responses, not unique markets. To inspect the latest detected
candidates in either database:

```sql
WITH latest AS (
    SELECT DISTINCT ON (source, market_id, jurisdiction)
           source, market_id, jurisdiction, classification, matched_entities, detected_at, _id
    FROM compliance.detections
    ORDER BY source, market_id, jurisdiction, detected_at DESC, _id DESC
)
SELECT source, market_id, jurisdiction, classification, matched_entities, detected_at
FROM latest
WHERE classification <> 'no-match'
ORDER BY detected_at DESC, _id DESC
LIMIT 20;
```

Type `\q` to exit `psql`. The [agent data guide](docs/agent-data-guide.md)
explains the read-only roles, database layout, and common interpretation traps.

The dashboard and `/api/summary`, `/api/detections`, and `/api/evidence` read
local data. Set `API_KEY` to require the `X-API-Key` header on `/api/*`. This is
a simple shared key; the dashboard and `/health` remain unprotected. The local
configuration is not a production deployment.

## Learn more

- [Five-part article series in English](docs/publicacao/en/part-1-what-the-market-thought.md)
  and [Portuguese](docs/publicacao/pt/parte-1-o-que-o-mercado-achava.md).
- [Portuguese tutorial](docs/publicacao/artigo-medium.md), with additional
  examples and guidance on interpreting results.
- [Endpoint manifest](docs/endpoint-manifest.md), the versioned reference for
  the documented Kalshi surface. An inventory entry does not guarantee
  execution or real-world coverage.
- [Documentation index](docs/README.md) and [architecture decision records](docs/adr/README.md).

## Tests

```bash
docker compose run --rm app python -m pytest -q
```

To include PostgreSQL integration tests, run this command on the host:

```bash
python tools/run_integration_tests.py
```

It creates a temporary Compose project with a random name and its own databases,
checks a unique marker before writing, and removes that project's volumes when
finished. Do not run the integration tests against existing databases.

## License

Licensed under the [MIT License](LICENSE). Copyright © 2026 Franklin Ferreira.
To cite this project, see [CITATION.cff](CITATION.cff).
