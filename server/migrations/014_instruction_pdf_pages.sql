-- A single document can use the full 60-page allowance of a preset.
-- Existing rows satisfy the new constraint. Skip the DDL on later boots.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint
               WHERE conrelid = 'instruction_documents'::regclass
                 AND conname = 'instruction_documents_pages_check') THEN
        ALTER TABLE instruction_documents
            DROP CONSTRAINT instruction_documents_pages_check,
            ADD CONSTRAINT instruction_documents_pages_60_check CHECK (pages BETWEEN 1 AND 60);
    END IF;
END
$$;
