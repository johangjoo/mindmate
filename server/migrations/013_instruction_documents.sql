-- User ownership is inherited from instruction_presets. No uploaded PDF bytes
-- are retained. Both the preset and document cascades apply on account removal.
CREATE TABLE IF NOT EXISTS instruction_documents (
    preset_id     UUID NOT NULL REFERENCES instruction_presets(id) ON DELETE CASCADE,
    doc_index     SMALLINT NOT NULL CHECK (doc_index BETWEEN 0 AND 2),
    name          TEXT NOT NULL CHECK (length(name) BETWEEN 5 AND 120),
    pages         INTEGER NOT NULL CHECK (pages BETWEEN 1 AND 30),
    source_sha256 TEXT NOT NULL CHECK (length(source_sha256) = 64),
    use_memory    BOOLEAN NOT NULL,
    PRIMARY KEY (preset_id, doc_index),
    UNIQUE (preset_id, name)
);

CREATE TABLE IF NOT EXISTS instruction_document_chunks (
    preset_id   UUID NOT NULL,
    doc_index   SMALLINT NOT NULL,
    chunk_index INTEGER NOT NULL CHECK (chunk_index >= 0),
    page        INTEGER NOT NULL CHECK (page > 0),
    text        TEXT NOT NULL CHECK (length(text) > 0),
    embedding   VECTOR(1536) NOT NULL,
    PRIMARY KEY (preset_id, doc_index, chunk_index),
    FOREIGN KEY (preset_id, doc_index)
        REFERENCES instruction_documents(preset_id, doc_index) ON DELETE CASCADE
);
