-- Bronze layer: raw, append-only landing tables.
--
-- Design choice: every fetch is stored as a full, untouched JSON snapshot,
-- not mapped into rigid columns. Kalshi's own OpenAPI spec already shows
-- deprecated fields being phased out in favor of new ones (e.g. title/subtitle
-- -> yes_sub_title/no_sub_title) — a fixed-column schema would silently drop
-- data on the next API change. JSONB keeps everything and lets Postgres query
-- into it directly (GIN index below) until a dbt model turns this into a
-- clean star schema on top (silver/gold layers — next step, not in this pass).
--
-- One row per fetch, not one row per market: this is a time series of
-- snapshots, which is exactly what compliance evidence needs (price/volume
-- *as of* a specific timestamp), and what a later dbt model would window
-- over to build fact_price_tick.

CREATE TABLE IF NOT EXISTS kalshi_markets_raw (
    id           BIGSERIAL PRIMARY KEY,
    ticker       TEXT NOT NULL,
    event_ticker TEXT,
    fetched_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_json     JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kalshi_markets_raw_ticker ON kalshi_markets_raw (ticker, fetched_at DESC);
CREATE INDEX IF NOT EXISTS idx_kalshi_markets_raw_gin    ON kalshi_markets_raw USING GIN (raw_json);

CREATE TABLE IF NOT EXISTS kalshi_events_raw (
    id           BIGSERIAL PRIMARY KEY,
    event_ticker TEXT NOT NULL,
    is_mve       BOOLEAN NOT NULL DEFAULT false,  -- from /events/multivariate vs /events
    fetched_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_json     JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kalshi_events_raw_ticker ON kalshi_events_raw (event_ticker, fetched_at DESC);

-- Series sit above events/markets and carry Kalshi's own category/tags —
-- a structured classification signal for the detection layer, instead of
-- inferring category from free-text titles alone.
CREATE TABLE IF NOT EXISTS kalshi_series_raw (
    id         BIGSERIAL PRIMARY KEY,
    ticker     TEXT NOT NULL,
    category   TEXT,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_json   JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kalshi_series_raw_ticker ON kalshi_series_raw (ticker, fetched_at DESC);
CREATE INDEX IF NOT EXISTS idx_kalshi_series_raw_category ON kalshi_series_raw (category);

CREATE TABLE IF NOT EXISTS polymarket_markets_raw (
    id           BIGSERIAL PRIMARY KEY,
    condition_id TEXT NOT NULL,
    fetched_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_json     JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_polymarket_markets_raw_id  ON polymarket_markets_raw (condition_id, fetched_at DESC);
CREATE INDEX IF NOT EXISTS idx_polymarket_markets_raw_gin ON polymarket_markets_raw USING GIN (raw_json);

CREATE TABLE IF NOT EXISTS polymarket_events_raw (
    id         BIGSERIAL PRIMARY KEY,
    event_id   TEXT NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_json   JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_polymarket_events_raw_id ON polymarket_events_raw (event_id, fetched_at DESC);

-- Evidence-timeline tables (roadmap step 4). Populated on demand for markets
-- the detection layer has flagged, not by the blanket market/event/series
-- sweep — see capture/kalshi/capture.py. Same bronze philosophy: append-only
-- raw snapshots, one row per fetch (orderbook/candlesticks) or per record
-- (trades), full untouched JSON in raw_json.

-- One row per orderbook fetch = a point-in-time snapshot of the resting book.
CREATE TABLE IF NOT EXISTS kalshi_orderbook_raw (
    id         BIGSERIAL PRIMARY KEY,
    ticker     TEXT NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_json   JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kalshi_orderbook_raw_ticker ON kalshi_orderbook_raw (ticker, fetched_at DESC);

-- One row per executed trade (public tape). trade_id is Kalshi's own id;
-- dedupe on it in the silver layer since overlapping time windows across runs
-- will re-fetch the same trade.
CREATE TABLE IF NOT EXISTS kalshi_trades_raw (
    id         BIGSERIAL PRIMARY KEY,
    trade_id   TEXT NOT NULL,
    ticker     TEXT NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_json   JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kalshi_trades_raw_trade  ON kalshi_trades_raw (trade_id);
CREATE INDEX IF NOT EXISTS idx_kalshi_trades_raw_ticker ON kalshi_trades_raw (ticker, fetched_at DESC);

-- One row per candlesticks fetch = the full OHLC/volume response for one
-- market over one requested (start_ts, end_ts, period_interval) window.
CREATE TABLE IF NOT EXISTS kalshi_candlesticks_raw (
    id              BIGSERIAL PRIMARY KEY,
    ticker          TEXT NOT NULL,
    series_ticker   TEXT,
    period_interval INTEGER,      -- candle width in minutes, as requested
    start_ts        BIGINT,       -- unix seconds, request window start
    end_ts          BIGINT,       -- unix seconds, request window end
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_json        JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kalshi_candlesticks_raw_ticker ON kalshi_candlesticks_raw (ticker, fetched_at DESC);

-- Polymarket CLOB evidence-timeline tables. Keyed by ERC-1155 token id (the
-- `clobTokenIds` on a Gamma market), not conditionId. Same targeted, on-demand
-- population as the Kalshi orderbook/candlestick tables above.

-- One row per order-book fetch = a snapshot of the full book for one token.
CREATE TABLE IF NOT EXISTS polymarket_clob_book_raw (
    id         BIGSERIAL PRIMARY KEY,
    token_id   TEXT NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_json   JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_polymarket_clob_book_raw_token ON polymarket_clob_book_raw (token_id, fetched_at DESC);

-- One row per prices-history fetch = the full {history: [{t, p}, ...]} response
-- for one token over one requested window.
CREATE TABLE IF NOT EXISTS polymarket_price_history_raw (
    id         BIGSERIAL PRIMARY KEY,
    token_id   TEXT NOT NULL,
    fidelity   INTEGER,   -- sample spacing in minutes, as requested
    start_ts   BIGINT,    -- unix seconds, request window start (nullable if interval used)
    end_ts     BIGINT,    -- unix seconds, request window end
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw_json   JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_polymarket_price_history_raw_token ON polymarket_price_history_raw (token_id, fetched_at DESC);

-- Detection layer output (roadmap step 3). One row per (raw record, jurisdiction)
-- that matched — the derived "this market references jurisdiction X and falls in
-- legal bucket Y" signal, computed FROM the *_raw tables, not the live API.
-- Re-runnable: append-only, timestamped, so re-running detection after the
-- entity list grows keeps the earlier verdicts as an audit trail.
CREATE TABLE IF NOT EXISTS market_detections (
    id               BIGSERIAL PRIMARY KEY,
    source           TEXT NOT NULL,   -- 'kalshi_market' | 'polymarket_market' | 'kalshi_event' | ...
    market_id        TEXT NOT NULL,   -- ticker / condition_id / event id, per source
    jurisdiction     TEXT NOT NULL,   -- e.g. 'BR'
    classification   TEXT NOT NULL,   -- 'prohibited' | 'financial-referential' | 'needs-manual-review'
    matched_entities JSONB NOT NULL,  -- [{name, category, theme, term, snippet}, ...]
    raw_ref          BIGINT,          -- id of the *_raw row this verdict was computed from
    detected_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_market_detections_lookup  ON market_detections (source, market_id, detected_at DESC);
CREATE INDEX IF NOT EXISTS idx_market_detections_class   ON market_detections (jurisdiction, classification);

-- Evidence packages (roadmap step 4). One row per generated package: a frozen,
-- tamper-evident bundle for a single flagged market. package_json holds the whole
-- self-contained package (frozen snapshot + detection verdict + price/volume
-- timeline); package_sha256 is over that JSON so any later edit is detectable.
-- Markets can be edited or removed upstream, so this is deliberately a snapshot,
-- not a live reference (docs/project-context.md step 4).
CREATE TABLE IF NOT EXISTS evidence_packages (
    id             BIGSERIAL PRIMARY KEY,
    source         TEXT NOT NULL,   -- 'kalshi_market' | 'polymarket_market' | ...
    market_id      TEXT NOT NULL,
    jurisdiction   TEXT NOT NULL,
    classification TEXT NOT NULL,
    package_sha256 TEXT NOT NULL,   -- integrity hash over package_json
    generated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    package_json   JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evidence_packages_lookup ON evidence_packages (source, market_id, generated_at DESC);
CREATE INDEX IF NOT EXISTS idx_evidence_packages_class  ON evidence_packages (jurisdiction, classification);

-- Bookkeeping: lets run_capture.py log each ingestion run (start, end, rows
-- captured, error) — useful once this is on a scheduler and you need to know
-- if a 3am run silently failed.
CREATE TABLE IF NOT EXISTS capture_runs (
    id           BIGSERIAL PRIMARY KEY,
    source       TEXT NOT NULL,           -- 'kalshi' | 'polymarket'
    resource     TEXT NOT NULL,           -- 'markets' | 'events'
    started_at   TIMESTAMPTZ NOT NULL,
    finished_at  TIMESTAMPTZ,
    rows_written INTEGER,
    error        TEXT
);
