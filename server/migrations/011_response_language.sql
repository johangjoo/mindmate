-- Existing accounts keep Korean. This revision is independent of profile and voice edits.
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS response_language TEXT NOT NULL DEFAULT 'ko'
        CONSTRAINT users_response_language_valid CHECK (response_language IN ('ko','ja','en','zh','auto')),
    ADD COLUMN IF NOT EXISTS response_language_version BIGINT NOT NULL DEFAULT 0
        CONSTRAINT users_response_language_version_valid CHECK (response_language_version BETWEEN 0 AND 9007199254740991);
