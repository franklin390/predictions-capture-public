CREATE TABLE IF NOT EXISTS operations.fanout_checkpoints (
    parent_endpoint_key TEXT PRIMARY KEY,
    last_response_id BIGINT NOT NULL DEFAULT 0,
    _stored_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE operations.fanout_checkpoints IS 'Per-parent raw-response watermark used to derive child capture tasks exactly once.';
COMMENT ON COLUMN operations.fanout_checkpoints.parent_endpoint_key IS 'Raw endpoint whose preserved responses supply fan-out identifiers.';
COMMENT ON COLUMN operations.fanout_checkpoints.last_response_id IS 'Highest raw.endpoint_responses identifier fully converted into child tasks.';
COMMENT ON COLUMN operations.fanout_checkpoints._stored_at IS 'Timestamp when the fan-out checkpoint was first persisted.';
COMMENT ON COLUMN operations.fanout_checkpoints.updated_at IS 'Timestamp when the fan-out watermark last advanced.';
