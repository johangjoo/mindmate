-- MindMate 장기기억 스키마 (PostgreSQL + pgvector)
-- 멱등: 서버 startup(ensure_schema)과 docker init 양쪽에서 안전하게 재실행 가능.

CREATE EXTENSION IF NOT EXISTS vector;

-- 사용자 프로필 (기존 Mongo users 포팅; user_id는 TEXT)
CREATE TABLE IF NOT EXISTS users (
    user_id     TEXT PRIMARY KEY,
    user_name   TEXT NOT NULL,
    age         INT,
    birth_date  DATE,
    persona     TEXT,
    robot_name  TEXT,
    job         TEXT,
    living_info TEXT,
    location    TEXT,
    habit       TEXT,
    api_key     TEXT NOT NULL,
    -- 세션 종료 시점마다 build_memory_block으로 재조립해 저장하는 "최종 메모리 프롬프트".
    -- 세션 시작 시 즉석 조립 대신 이 값을 꺼내 쓴다.
    memory_prompt            TEXT,
    memory_prompt_updated_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_users_name ON users(user_name);

-- 기존 users 테이블에 컬럼이 없으면 추가(멱등).
ALTER TABLE users ADD COLUMN IF NOT EXISTS memory_prompt TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS memory_prompt_updated_at TIMESTAMPTZ;

-- L0: 원본 세션
CREATE TABLE IF NOT EXISTS raw_sessions (
    session_id   TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL,
    session_date DATE,
    transcript   JSONB,
    raw_text     TEXT
);
CREATE INDEX IF NOT EXISTS idx_raw_user ON raw_sessions(user_id);

-- L1: 추출된 사실 (망각축 valid_until 포함)
CREATE TABLE IF NOT EXISTS memory_facts (
    memory_id     BIGSERIAL PRIMARY KEY,
    user_id       TEXT NOT NULL,
    content       TEXT NOT NULL,
    memory_type   TEXT,
    domain_tags   TEXT[],
    importance    INT,
    event_time    DATE,
    valid_until   DATE,
    source_session_id TEXT REFERENCES raw_sessions(session_id),
    embedding     VECTOR(1536),
    created_at    TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_facts_user ON memory_facts(user_id);
CREATE INDEX IF NOT EXISTS idx_facts_vec  ON memory_facts USING hnsw (embedding vector_cosine_ops);

-- L3: reflection (이후 단계에서 채움)
CREATE TABLE IF NOT EXISTS reflections (
    reflection_id     BIGSERIAL PRIMARY KEY,
    user_id           TEXT NOT NULL,
    summary           TEXT,
    source_memory_ids BIGINT[],
    embedding         VECTOR(1536),
    created_at        TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_refl_user ON reflections(user_id);

-- 실험 결과 로그 (검증 하네스용)
CREATE TABLE IF NOT EXISTS eval_results (
    id                BIGSERIAL PRIMARY KEY,
    test_name         TEXT,
    dataset           TEXT,
    question_id       TEXT,
    question_type     TEXT,
    user_id           TEXT,
    model_answer      TEXT,
    gold_answer       TEXT,
    correct           INT,
    prompt_tokens     INT,
    completion_tokens INT,
    latency_sec       REAL,
    created_at        TIMESTAMPTZ DEFAULT NOW()
);
