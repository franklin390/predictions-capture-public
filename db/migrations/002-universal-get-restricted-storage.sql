-- Apply to both logical databases after the initial bootstrap.
CREATE SCHEMA IF NOT EXISTS restricted_raw;

ALTER TABLE operations.endpoint_registry
    ADD COLUMN IF NOT EXISTS data_classification TEXT NOT NULL DEFAULT 'public'
        CHECK (data_classification IN ('public', 'restricted_financial', 'restricted_identity', 'restricted_unknown')),
    ADD COLUMN IF NOT EXISTS execution_scope TEXT NOT NULL DEFAULT 'public'
        CHECK (execution_scope IN ('public', 'restricted'));

CREATE TABLE IF NOT EXISTS restricted_raw.endpoint_responses (LIKE raw.endpoint_responses INCLUDING DEFAULTS INCLUDING IDENTITY INCLUDING CONSTRAINTS);
CREATE INDEX IF NOT EXISTS restricted_endpoint_responses_endpoint_time_idx ON restricted_raw.endpoint_responses (endpoint_key, _stored_at DESC);
CREATE INDEX IF NOT EXISTS restricted_endpoint_responses_run_idx ON restricted_raw.endpoint_responses (_run_id, _stored_at DESC);
CREATE INDEX IF NOT EXISTS restricted_endpoint_responses_time_brin_idx ON restricted_raw.endpoint_responses USING BRIN (_stored_at);
CREATE INDEX IF NOT EXISTS restricted_endpoint_responses_json_gin_idx ON restricted_raw.endpoint_responses USING GIN (payload_json jsonb_path_ops);

DO $$
DECLARE app_role TEXT := current_database() || '_app';
BEGIN
    EXECUTE format('GRANT USAGE ON SCHEMA restricted_raw TO %I', app_role);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA restricted_raw TO %I', app_role);
    EXECUTE format('GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA restricted_raw TO %I', app_role);
END $$;

COMMENT ON SCHEMA restricted_raw IS 'Append-only restricted API payloads; not available to standard BI or dashboard readers.';
COMMENT ON TABLE restricted_raw.endpoint_responses IS 'Universal append-only envelope for restricted financial, account, identity and unknown-sensitivity read responses.';
COMMENT ON COLUMN operations.endpoint_registry.data_classification IS 'Sensitivity classification governing restricted storage and access control for this endpoint response.';
COMMENT ON COLUMN operations.endpoint_registry.execution_scope IS 'Collector scope used to run this endpoint: public or restricted.';
