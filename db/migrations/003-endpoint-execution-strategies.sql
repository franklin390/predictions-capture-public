-- Apply to each logical source database. This is operational metadata only:
-- captured API bytes remain immutable in raw.endpoint_responses or
-- restricted_raw.endpoint_responses.
CREATE TABLE IF NOT EXISTS operations.endpoint_execution_strategies (
    endpoint_key TEXT PRIMARY KEY REFERENCES operations.endpoint_registry(endpoint) ON DELETE CASCADE,
    _stored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    strategy_kind TEXT NOT NULL CHECK (strategy_kind IN (
        'poll', 'fanout', 'parameterized_get', 'signed_get', 'restricted_social',
        'restricted_get', 'inventory_only'
    )),
    readiness TEXT NOT NULL CHECK (readiness IN (
        'ready', 'blocked_configuration', 'blocked_discovery', 'blocked_query_seed',
        'blocked_adapter', 'inventory_only'
    )),
    storage_schema TEXT NOT NULL CHECK (storage_schema IN ('raw', 'restricted_raw')),
    required_inputs JSONB NOT NULL DEFAULT '[]'::jsonb,
    parent_endpoint_keys JSONB NOT NULL DEFAULT '[]'::jsonb,
    rationale TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS endpoint_execution_strategies_readiness_idx
    ON operations.endpoint_execution_strategies (readiness, strategy_kind, updated_at DESC);

COMMENT ON TABLE operations.endpoint_execution_strategies IS 'Versioned local execution readiness for each documented endpoint; distinguishes registry eligibility from a request that can safely run now.';
COMMENT ON COLUMN operations.endpoint_execution_strategies.endpoint_key IS 'Stable endpoint registry key this strategy governs.';
COMMENT ON COLUMN operations.endpoint_execution_strategies._stored_at IS 'Timestamp when this endpoint strategy row was first stored.';
COMMENT ON COLUMN operations.endpoint_execution_strategies.strategy_kind IS 'Collector pattern: poll, fanout, parameterized, signed, restricted social, restricted generic or inventory-only.';
COMMENT ON COLUMN operations.endpoint_execution_strategies.readiness IS 'Current safe execution state; blocked states identify missing configuration, discovery, query seed or adapter.';
COMMENT ON COLUMN operations.endpoint_execution_strategies.storage_schema IS 'Raw response schema selected from the endpoint sensitivity classification.';
COMMENT ON COLUMN operations.endpoint_execution_strategies.required_inputs IS 'Non-secret prerequisites, including configuration flags, credentials by name, path identifiers and query seeds.';
COMMENT ON COLUMN operations.endpoint_execution_strategies.parent_endpoint_keys IS 'Documented parent endpoints whose preserved responses can supply required identifiers.';
COMMENT ON COLUMN operations.endpoint_execution_strategies.rationale IS 'Human-readable reason for the selected strategy and readiness.';
COMMENT ON COLUMN operations.endpoint_execution_strategies.updated_at IS 'Timestamp when a synchronizer last recomputed this local strategy.';
