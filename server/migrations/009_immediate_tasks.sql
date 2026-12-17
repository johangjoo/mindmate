-- Schedule extraction receipts are separate from P5 fact completion.
-- No historical/raw-only backfill; only still-pending saved conversations.
CREATE TABLE IF NOT EXISTS session_task_processing (
    session_id TEXT PRIMARY KEY REFERENCES raw_sessions(session_id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    session_date DATE NOT NULL,
    enqueue_id BIGINT NOT NULL,
    registered_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    prompt_version TEXT,
    result JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS idx_session_tasks_pending
    ON session_task_processing (user_id, session_date, enqueue_id)
    WHERE completed_at IS NULL;

-- task_id deliberately has no FK: deletion must not erase its deduplication receipt.
CREATE TABLE IF NOT EXISTS task_processing_events (
    event_id BIGSERIAL PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    source_session_id TEXT REFERENCES raw_sessions(session_id) ON DELETE SET NULL,
    operation_index INTEGER,
    source_session_date DATE,
    source_enqueue_id BIGINT,
    source_turn_index INTEGER,
    source_quote TEXT,
    action TEXT NOT NULL CHECK (action IN ('create','update','cancel','complete','duplicate','stale','deleted')),
    task_id BIGINT NOT NULL,
    old_revision INTEGER,
    new_revision INTEGER,
    task_snapshot JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source_session_id, operation_index)
);
CREATE INDEX IF NOT EXISTS idx_task_processing_history
    ON task_processing_events (user_id, task_id, event_id DESC);

INSERT INTO session_task_processing (session_id,user_id,session_date,enqueue_id,registered_at)
SELECT p.session_id,p.user_id,r.session_date,p.enqueue_id,p.enqueued_at
FROM memory_pending_sessions p JOIN raw_sessions r ON r.session_id=p.session_id
WHERE p.completed_at IS NULL AND r.user_id=p.user_id AND r.session_date IS NOT NULL
  AND r.character_id IS NOT DISTINCT FROM p.character_id
ON CONFLICT (session_id) DO NOTHING;
