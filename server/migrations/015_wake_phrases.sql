-- NULL aliases means an outstanding or failed job. An empty array is a valid result.
CREATE TABLE IF NOT EXISTS robot_wake_phrases (
    user_id       TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    name_key      TEXT NOT NULL CHECK (name_key ~ '^[가-힣]{2,12}$'),
    aliases       TEXT[] CHECK (cardinality(aliases) <= 8),
    retry_after   TIMESTAMPTZ,
    failed        BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (user_id, name_key),
    CHECK ((aliases IS NULL) = (retry_after IS NOT NULL))
);
