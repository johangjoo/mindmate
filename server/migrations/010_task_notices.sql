-- T113: new notification purposes; no backfill of old task notifications.
ALTER TABLE reminder_deliveries ADD COLUMN IF NOT EXISTS notice_kind TEXT NOT NULL DEFAULT 'reminder'
    CHECK (notice_kind IN ('reminder','followup'));

CREATE TABLE IF NOT EXISTS task_notice_policy (
    singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    activated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
INSERT INTO task_notice_policy(singleton) VALUES(TRUE) ON CONFLICT(singleton) DO NOTHING;

-- Keep the receipt even after deletion; fresh task joins decide its visibility.
CREATE TABLE IF NOT EXISTS task_mobile_notices (
    notice_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    task_id BIGINT NOT NULL,
    task_version TEXT NOT NULL,
    notice_kind TEXT NOT NULL DEFAULT 'last_chance' CHECK (notice_kind='last_chance'),
    title TEXT NOT NULL,
    due_date DATE NOT NULL,
    due_time TIME,
    timezone TEXT NOT NULL,
    available_at TIMESTAMPTZ NOT NULL,
    send_before_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    seen_at TIMESTAMPTZ,
    dismissed_at TIMESTAMPTZ,
    UNIQUE(user_id,task_id,task_version)
);
CREATE INDEX IF NOT EXISTS idx_task_mobile_notices_user ON task_mobile_notices(user_id,created_at DESC);

-- Push ownership is immutable. Releasing an endpoint permits a new subscription,
-- while the old delivery receipts keep their original user/subscription identity.
CREATE TABLE IF NOT EXISTS web_push_subscriptions (
    subscription_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    endpoint TEXT NOT NULL,
    endpoint_hash TEXT NOT NULL,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    revision BIGINT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deactivated_at TIMESTAMPTZ,
    released_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_web_push_endpoint_owner
    ON web_push_subscriptions(endpoint_hash) WHERE released_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_web_push_user ON web_push_subscriptions(user_id);
CREATE TABLE IF NOT EXISTS web_push_attempts (
    notice_id TEXT NOT NULL REFERENCES task_mobile_notices(notice_id) ON DELETE CASCADE,
    subscription_id TEXT NOT NULL REFERENCES web_push_subscriptions(subscription_id) ON DELETE CASCADE,
    state TEXT NOT NULL CHECK (state IN ('claimed','sent','unknown','failed','skipped','expired')),
    claimed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    http_status INTEGER,
    PRIMARY KEY(notice_id,subscription_id)
);
