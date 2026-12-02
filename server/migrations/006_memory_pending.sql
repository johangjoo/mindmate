-- P5: raw text remains in raw_sessions. Completed rows are idempotency receipts.
-- Deliberately no backfill of historical sessions.
CREATE TABLE IF NOT EXISTS memory_pending_sessions (
    enqueue_id BIGSERIAL PRIMARY KEY,
    session_id TEXT NOT NULL UNIQUE REFERENCES raw_sessions(session_id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    character_id TEXT NOT NULL REFERENCES characters(character_id),
    enqueued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    batch_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_memory_pending_active
    ON memory_pending_sessions (user_id, character_id, enqueue_id)
    WHERE completed_at IS NULL;
