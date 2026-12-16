\connect kalshi
\ir /docker-entrypoint-initdb.d/source-common.psql

CREATE TABLE raw.markets (
    _id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticker TEXT NOT NULL,
    event_ticker TEXT,
    _stored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _source_updated_at TIMESTAMPTZ,
    _run_id BIGINT REFERENCES operations.endpoint_runs(_id),
    _request_id BIGINT REFERENCES operations.http_requests(_id),
    _payload_sha256 TEXT NOT NULL,
    _schema_version SMALLINT NOT NULL DEFAULT 1,
    _payload JSONB NOT NULL
);
CREATE INDEX markets_ticker_stored_idx ON raw.markets (ticker, _stored_at DESC);
CREATE INDEX markets_stored_brin_idx ON raw.markets USING BRIN (_stored_at);
CREATE INDEX markets_payload_gin_idx ON raw.markets USING GIN (_payload jsonb_path_ops);

CREATE TABLE raw.events (
    _id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_ticker TEXT NOT NULL,
    is_multivariate BOOLEAN NOT NULL DEFAULT false,
    _stored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _source_updated_at TIMESTAMPTZ,
    _run_id BIGINT REFERENCES operations.endpoint_runs(_id),
    _request_id BIGINT REFERENCES operations.http_requests(_id),
    _payload_sha256 TEXT NOT NULL,
    _schema_version SMALLINT NOT NULL DEFAULT 1,
    _payload JSONB NOT NULL
);
CREATE INDEX events_ticker_stored_idx ON raw.events (event_ticker, _stored_at DESC);
CREATE INDEX events_stored_brin_idx ON raw.events USING BRIN (_stored_at);

CREATE TABLE raw.series (
    _id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticker TEXT NOT NULL,
    category TEXT,
    _stored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _run_id BIGINT REFERENCES operations.endpoint_runs(_id),
    _request_id BIGINT REFERENCES operations.http_requests(_id),
    _payload_sha256 TEXT NOT NULL,
    _schema_version SMALLINT NOT NULL DEFAULT 1,
    _payload JSONB NOT NULL
);
CREATE INDEX series_ticker_stored_idx ON raw.series (ticker, _stored_at DESC);
CREATE INDEX series_category_idx ON raw.series (category);

CREATE TABLE raw.order_books (
    _id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticker TEXT NOT NULL,
    _stored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _run_id BIGINT REFERENCES operations.endpoint_runs(_id),
    _request_id BIGINT REFERENCES operations.http_requests(_id),
    _payload_sha256 TEXT NOT NULL,
    _schema_version SMALLINT NOT NULL DEFAULT 1,
    _payload JSONB NOT NULL
);
CREATE INDEX order_books_ticker_stored_idx ON raw.order_books (ticker, _stored_at DESC);
CREATE INDEX order_books_stored_brin_idx ON raw.order_books USING BRIN (_stored_at);

CREATE TABLE raw.trades (
    _id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trade_id TEXT NOT NULL,
    ticker TEXT NOT NULL,
    _stored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    _run_id BIGINT REFERENCES operations.endpoint_runs(_id),
    _request_id BIGINT REFERENCES operations.http_requests(_id),
    _payload_sha256 TEXT NOT NULL,
    _schema_version SMALLINT NOT NULL DEFAULT 1,
    _payload JSONB NOT NULL
);
CREATE INDEX trades_id_idx ON raw.trades (trade_id);
CREATE INDEX trades_ticker_stored_idx ON raw.trades (ticker, _stored_at DESC);

CREATE TABLE raw.candlesticks (
    _id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticker TEXT NOT NULL,
    series_ticker TEXT,
    period_interval INTEGER,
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
CREATE INDEX candlesticks_ticker_stored_idx ON raw.candlesticks (ticker, _stored_at DESC);

CREATE VIEW analytics.integration_health AS
SELECT
    'kalshi'::text AS source,
    endpoint,
    status,
    started_at,
    heartbeated_at,
    finished_at,
    rows_written,
    error
FROM operations.endpoint_runs;

COMMENT ON TABLE raw.markets IS 'Append-only Kalshi market payload snapshots.';
COMMENT ON TABLE raw.events IS 'Append-only Kalshi event payload snapshots.';
COMMENT ON TABLE raw.series IS 'Append-only Kalshi series payload snapshots.';
COMMENT ON TABLE raw.order_books IS 'Append-only Kalshi order book response snapshots.';
COMMENT ON TABLE raw.trades IS 'Append-only Kalshi public trade payloads.';
COMMENT ON TABLE raw.candlesticks IS 'Append-only Kalshi candlestick response snapshots.';
COMMENT ON COLUMN raw.markets._stored_at IS 'Timestamp at which PostgreSQL persisted this snapshot.';
COMMENT ON COLUMN raw.markets._observed_at IS 'Timestamp at which the capture client observed the source response.';
COMMENT ON COLUMN raw.markets._payload_sha256 IS 'SHA-256 of canonical JSON payload for integrity checks.';
COMMENT ON COLUMN raw.events.is_multivariate IS 'True when captured through Kalshi multivariate event discovery.';
