\connect polymarket
\ir /docker-entrypoint-initdb.d/source-common.psql

CREATE TABLE raw.markets (
    _id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    condition_id TEXT NOT NULL,
    _stored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _source_updated_at TIMESTAMPTZ,
    _run_id BIGINT REFERENCES operations.endpoint_runs(_id),
    _request_id BIGINT REFERENCES operations.http_requests(_id),
    _payload_sha256 TEXT NOT NULL,
    _schema_version SMALLINT NOT NULL DEFAULT 1,
    _payload JSONB NOT NULL
);
CREATE INDEX markets_condition_stored_idx ON raw.markets (condition_id, _stored_at DESC);
CREATE INDEX markets_stored_brin_idx ON raw.markets USING BRIN (_stored_at);
CREATE INDEX markets_payload_gin_idx ON raw.markets USING GIN (_payload jsonb_path_ops);

CREATE TABLE raw.events (
    _id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id TEXT NOT NULL,
    _stored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _source_updated_at TIMESTAMPTZ,
    _run_id BIGINT REFERENCES operations.endpoint_runs(_id),
    _request_id BIGINT REFERENCES operations.http_requests(_id),
    _payload_sha256 TEXT NOT NULL,
    _schema_version SMALLINT NOT NULL DEFAULT 1,
    _payload JSONB NOT NULL
);
CREATE INDEX events_id_stored_idx ON raw.events (event_id, _stored_at DESC);
CREATE INDEX events_stored_brin_idx ON raw.events USING BRIN (_stored_at);

CREATE TABLE raw.series (
    _id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    series_id TEXT NOT NULL,
    _stored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _run_id BIGINT REFERENCES operations.endpoint_runs(_id),
    _request_id BIGINT REFERENCES operations.http_requests(_id),
    _payload_sha256 TEXT NOT NULL,
    _schema_version SMALLINT NOT NULL DEFAULT 1,
    _payload JSONB NOT NULL
);
CREATE INDEX series_id_stored_idx ON raw.series (series_id, _stored_at DESC);

CREATE TABLE raw.clob_books (
    _id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    token_id TEXT NOT NULL,
    _stored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _run_id BIGINT REFERENCES operations.endpoint_runs(_id),
    _request_id BIGINT REFERENCES operations.http_requests(_id),
    _payload_sha256 TEXT NOT NULL,
    _schema_version SMALLINT NOT NULL DEFAULT 1,
    _payload JSONB NOT NULL
);
CREATE INDEX clob_books_token_stored_idx ON raw.clob_books (token_id, _stored_at DESC);
CREATE INDEX clob_books_stored_brin_idx ON raw.clob_books USING BRIN (_stored_at);

CREATE TABLE raw.price_history (
    _id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    token_id TEXT NOT NULL,
    fidelity INTEGER,
    start_ts BIGINT,
    end_ts BIGINT,
    _stored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _run_id BIGINT REFERENCES operations.endpoint_runs(_id),
    _request_id BIGINT REFERENCES operations.http_requests(_id),
    _payload_sha256 TEXT NOT NULL,
    _schema_version SMALLINT NOT NULL DEFAULT 1,
    _payload JSONB NOT NULL
);
CREATE INDEX price_history_token_stored_idx ON raw.price_history (token_id, _stored_at DESC);
CREATE INDEX price_history_stored_brin_idx ON raw.price_history USING BRIN (_stored_at);

CREATE VIEW analytics.integration_health AS
SELECT
    'polymarket'::text AS source,
    endpoint,
    status,
    started_at,
    heartbeated_at,
    finished_at,
    rows_written,
    error
FROM operations.endpoint_runs;

COMMENT ON TABLE raw.markets IS 'Append-only Polymarket Gamma market payload snapshots.';
COMMENT ON TABLE raw.events IS 'Append-only Polymarket Gamma event payload snapshots.';
COMMENT ON TABLE raw.series IS 'Append-only Polymarket series payload snapshots.';
COMMENT ON TABLE raw.clob_books IS 'Append-only Polymarket CLOB order book response snapshots.';
COMMENT ON TABLE raw.price_history IS 'Append-only Polymarket CLOB price-history response snapshots.';
COMMENT ON COLUMN raw.markets._stored_at IS 'Timestamp at which PostgreSQL persisted this snapshot.';
COMMENT ON COLUMN raw.markets._observed_at IS 'Timestamp at which the capture client observed the source response.';
COMMENT ON COLUMN raw.markets._payload_sha256 IS 'SHA-256 of canonical JSON payload for integrity checks.';
