-- Explicit opt-in test tasks only. Ordinary tasks are retained after reminders.
ALTER TABLE future_tasks ADD COLUMN IF NOT EXISTS reminder_not_before TIMESTAMPTZ;
ALTER TABLE future_tasks ADD COLUMN IF NOT EXISTS delete_after_delivery BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE reminder_deliveries ADD COLUMN IF NOT EXISTS original_task_id BIGINT;
UPDATE reminder_deliveries SET original_task_id=task_id WHERE original_task_id IS NULL;
ALTER TABLE reminder_deliveries ADD COLUMN IF NOT EXISTS mobile_received_at TIMESTAMPTZ;
ALTER TABLE reminder_deliveries ADD COLUMN IF NOT EXISTS task_deleted_at TIMESTAMPTZ;
-- Keep a durable title/original ID/receipt even when an opted-in task is deleted.
ALTER TABLE reminder_deliveries ALTER COLUMN task_id DROP NOT NULL;
ALTER TABLE reminder_deliveries DROP CONSTRAINT IF EXISTS reminder_deliveries_task_id_fkey;
ALTER TABLE reminder_deliveries ADD CONSTRAINT reminder_deliveries_task_id_fkey
    FOREIGN KEY(task_id) REFERENCES future_tasks(task_id) ON DELETE SET NULL;
