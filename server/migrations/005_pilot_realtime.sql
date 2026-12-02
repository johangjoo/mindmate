CREATE TABLE IF NOT EXISTS pilot_realtime_grants (
    user_id TEXT PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    quota_day DATE,
    issued INTEGER NOT NULL DEFAULT 0 CHECK (issued >= 0),
    last_issued TIMESTAMPTZ
);
