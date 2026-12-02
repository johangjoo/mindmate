-- T-101: one common memory scope per user. Source transcripts/characters stay intact.
-- Explicit public schema: frozen experiment schemas must never be migrated here.
-- No extraction, embedding generation, expiration, reactivation or content rewrite.
WITH converted AS (
    UPDATE public.memory_facts
    SET scope = 'shared', owner_character_id = NULL
    WHERE scope = 'character_private'
    RETURNING user_id
), legacy_sections AS (
    SELECT user_id FROM public.user_memory_sections WHERE section_key <> 'shared'
)
DELETE FROM public.user_memory_sections
WHERE user_id IN (SELECT user_id FROM converted UNION SELECT user_id FROM legacy_sections);

-- character_id is optional source metadata, not the queue's partition key.
ALTER TABLE public.memory_pending_sessions ALTER COLUMN character_id DROP NOT NULL;
CREATE INDEX IF NOT EXISTS idx_memory_pending_user_active
    ON public.memory_pending_sessions (user_id, enqueue_id)
    WHERE completed_at IS NULL;
