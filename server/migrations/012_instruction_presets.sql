-- Applying a preset copies its three profile fields to users. A later manual edit
-- can therefore leave no preset selected. Existing profiles are unchanged.
CREATE TABLE IF NOT EXISTS instruction_presets (
    id          UUID PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    title       TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 60),
    user_name   TEXT NOT NULL CHECK (length(user_name) BETWEEN 1 AND 80),
    robot_name  TEXT NOT NULL CHECK (length(robot_name) BETWEEN 1 AND 80),
    purpose     TEXT NOT NULL CHECK (length(purpose) <= 500),
    additional  TEXT NOT NULL CHECK (length(additional) <= 1500),
    persona     TEXT NOT NULL CHECK (length(persona) BETWEEN 1 AND 2000),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_instruction_presets_owner
    ON instruction_presets (user_id, created_at DESC, id DESC);
