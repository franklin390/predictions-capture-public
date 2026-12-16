-- Run after 005, once per source database. Legacy ledger rows are inspected
-- once by the new projector; already supported rows are not projected twice.
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'operations' AND table_name = 'projected_responses'
      AND column_name = 'disposition'
  ) THEN
    ALTER TABLE operations.projected_responses
      ADD COLUMN disposition TEXT NOT NULL DEFAULT 'legacy'
        CHECK (disposition IN ('projected', 'unsupported', 'legacy')),
      ADD COLUMN projector_version INTEGER NOT NULL DEFAULT 1 CHECK (projector_version > 0);
    ALTER TABLE operations.projected_responses ALTER COLUMN disposition SET DEFAULT 'projected';
  END IF;
END $$;
COMMENT ON COLUMN operations.projected_responses.disposition IS 'Whether a response was projected, was unsupported, or predates disposition tracking.';
COMMENT ON COLUMN operations.projected_responses.projector_version IS 'Projection mapping version last used to evaluate this response.';
DO $$
BEGIN
  EXECUTE format('GRANT SELECT, INSERT, UPDATE ON operations.projected_responses TO %I', current_database() || '_app');
END $$;
