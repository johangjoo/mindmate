-- Additive only. No existing tasks, facts or conversations are deleted.
ALTER TABLE future_tasks ADD COLUMN IF NOT EXISTS revision INTEGER NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS proactive_settings (
 user_id TEXT PRIMARY KEY REFERENCES users(user_id),
 body JSONB NOT NULL,
 version INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS proactive_devices (
 user_id TEXT PRIMARY KEY REFERENCES users(user_id),
 device_id TEXT UNIQUE NOT NULL,
 name TEXT NOT NULL,
 last_seen_at TIMESTAMPTZ NOT NULL,
 applied_settings_version INTEGER,
 revision INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS reminder_deliveries (
 delivery_id TEXT PRIMARY KEY,
 user_id TEXT NOT NULL REFERENCES users(user_id),
 task_id BIGINT NOT NULL REFERENCES future_tasks(task_id),
 task_version TEXT NOT NULL,
 device_id TEXT NOT NULL,
 title TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('preparing','playing','completed','interrupted','failed','unknown','expired','deferred')),
 occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 reason TEXT,
 UNIQUE(user_id, task_id, task_version)
);
