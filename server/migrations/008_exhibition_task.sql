-- A manually prepared exhibit alarm has no source conversation or turn.
ALTER TABLE future_tasks ALTER COLUMN source_session_id DROP NOT NULL;
ALTER TABLE future_tasks ALTER COLUMN source_quote DROP NOT NULL;
ALTER TABLE future_tasks ALTER COLUMN source_turn_index DROP NOT NULL;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
        WHERE conname='future_tasks_source_provenance' AND conrelid='future_tasks'::regclass) THEN
        ALTER TABLE future_tasks ADD CONSTRAINT future_tasks_source_provenance CHECK (
            (source_session_id IS NOT NULL AND source_turn_index IS NOT NULL AND source_quote IS NOT NULL)
            OR (source_session_id IS NULL AND source_turn_index IS NULL AND source_quote IS NULL
                AND source_key='exhibition:rehearsal')
        );
    END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS idx_future_tasks_exhibition_rehearsal
    ON future_tasks (user_id) WHERE source_session_id IS NULL;
