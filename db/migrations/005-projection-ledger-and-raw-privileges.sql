-- Apply as an administrative role to EACH source database before upgrading.
-- Existing responses deliberately replay once: the former high-water mark
-- cannot identify rows skipped by out-of-order commits. This may duplicate old
-- projected snapshots, but preserves all original rows and catches omissions.
CREATE TABLE IF NOT EXISTS operations.projected_responses (
    response_id BIGINT PRIMARY KEY REFERENCES raw.endpoint_responses (_id),
    projected_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
COMMENT ON TABLE operations.projected_responses IS 'Responses processed by the projection worker, recorded atomically with projected rows.';
COMMENT ON COLUMN operations.projected_responses.response_id IS 'Preserved response processed in the same transaction as its projections.';
COMMENT ON COLUMN operations.projected_responses.projected_at IS 'Time the response was recorded as processed.';

DO $$
DECLARE app_role TEXT := current_database() || '_app';
BEGIN
    EXECUTE format('GRANT SELECT, INSERT ON operations.projected_responses TO %I', app_role);
    EXECUTE format('REVOKE UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA raw, restricted_raw FROM %I', app_role);
    EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA raw REVOKE UPDATE, DELETE, TRUNCATE ON TABLES FROM %I', app_role);
    EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA restricted_raw REVOKE UPDATE, DELETE, TRUNCATE ON TABLES FROM %I', app_role);
END $$;
