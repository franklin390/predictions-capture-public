-- Watermark for the envelope -> normalized-table projector (run_projection.py).
-- Apply per source database when upgrading an existing installation. Fresh
-- databases create the checkpoint during initialization.
CREATE TABLE IF NOT EXISTS operations.projection_checkpoint (
    only_row         BOOLEAN PRIMARY KEY DEFAULT true CHECK (only_row),
    last_response_id BIGINT NOT NULL DEFAULT 0,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO operations.projection_checkpoint (only_row, last_response_id)
VALUES (true, 0) ON CONFLICT (only_row) DO NOTHING;

COMMENT ON TABLE operations.projection_checkpoint IS 'Watermark over raw.endpoint_responses._id for the envelope->normalized-table projector.';
