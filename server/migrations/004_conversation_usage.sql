-- Timing metadata only; existing conversations and memories are unchanged.
CREATE TABLE IF NOT EXISTS conversation_usage (
    user_id TEXT NOT NULL REFERENCES users(user_id),
    usage_id UUID NOT NULL,
    character_id TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    duration_seconds DOUBLE PRECISION NOT NULL CHECK (duration_seconds >= 0 AND duration_seconds <= 2678400),
    ended_at TIMESTAMPTZ,
    status TEXT NOT NULL CHECK (status IN ('active', 'completed', 'interrupted')),
    end_reason TEXT,
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, usage_id),
    CHECK ((status = 'active' AND ended_at IS NULL) OR (status <> 'active' AND ended_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS conversation_usage_user_started_idx
    ON conversation_usage (user_id, started_at DESC, usage_id DESC);
