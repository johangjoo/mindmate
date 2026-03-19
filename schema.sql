-- 1인 가구 AI 반려로봇 'MindMate' 데이터베이스 스키마 (v1.2 - LLM 최적화)

-- 1. 사용자 정보 (Users)
CREATE TABLE IF NOT EXISTS Users (
    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    birth_date DATE,
    address TEXT,
    living_status TEXT,
    health_notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. 로봇 정보 (Robots)
CREATE TABLE IF NOT EXISTS Robots (
    robot_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE,
    name TEXT DEFAULT 'MindMate',
    model_version TEXT,
    personality_type TEXT,
    battery_level INTEGER DEFAULT 100,
    status TEXT DEFAULT 'active',
    FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
);

-- 3. 대화 세션 (ConversationSessions)
-- 연속된 대화의 맥락을 그룹화하여 흐름 파악
CREATE TABLE IF NOT EXISTS ConversationSessions (
    session_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    start_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    end_time TIMESTAMP,
    session_summary TEXT, -- LLM이 생성한 대화 요약
    FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
);

-- 4. 고도화된 대화 기록 (Interactions)
-- LLM 필터링 및 상세 감정 분석 데이터 포함
CREATE TABLE IF NOT EXISTS Interactions (
    interaction_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    robot_id INTEGER NOT NULL,
    speaker_type TEXT CHECK(speaker_type IN ('user', 'robot')) NOT NULL,
    
    -- LLM 필터링 프로세스
    original_input TEXT, -- 필터링 전 원문 (디버깅용)
    filtered_content TEXT NOT NULL, -- LLM이 정제한 안전한 내용 (실제 서비스 노출용)
    filter_status TEXT DEFAULT 'passed', -- passed, flagged, blocked
    filter_reason TEXT, -- 필터링 사유 (예: '비속어', '개인정보')
    
    -- 응답 및 감정 분석
    robot_response TEXT,
    sentiment_label TEXT, -- positive, neutral, negative
    sentiment_score REAL, -- -1.0 (부정) ~ 1.0 (긍정)
    
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (session_id) REFERENCES ConversationSessions(session_id) ON DELETE CASCADE,
    FOREIGN KEY (robot_id) REFERENCES Robots(robot_id) ON DELETE CASCADE
);

-- 5. 상세 감정 분석 (SentimentDetails)
-- 더 정밀한 감정(기쁨, 분노 등)을 수치화
CREATE TABLE IF NOT EXISTS SentimentDetails (
    analysis_id INTEGER PRIMARY KEY AUTOINCREMENT,
    interaction_id INTEGER NOT NULL,
    emotion_type TEXT, -- joy, sadness, anger, fear, surprise
    intensity REAL, -- 0.0 ~ 1.0 강도
    FOREIGN KEY (interaction_id) REFERENCES Interactions(interaction_id) ON DELETE CASCADE
);

-- 6. 일상 일정 및 루틴 (Schedules)
CREATE TABLE IF NOT EXISTS Schedules (
    schedule_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    scheduled_time TIME NOT NULL,
    repeat_days TEXT,
    is_completed BOOLEAN DEFAULT FALSE,
    category TEXT,
    FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
);

-- 7. 건강 및 정서 로그 (HealthLogs)
CREATE TABLE IF NOT EXISTS HealthLogs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    mood_score INTEGER,
    sleep_hours REAL,
    activity_steps INTEGER,
    physical_condition TEXT,
    recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
);

-- 8. 비상 연락처 (EmergencyContacts)
CREATE TABLE IF NOT EXISTS EmergencyContacts (
    contact_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    relationship TEXT,
    phone_number TEXT NOT NULL,
    priority INTEGER,
    FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
);

-- 인덱스 추가 (조회 성능 최적화)
CREATE INDEX IF NOT EXISTS idx_interaction_session ON Interactions(session_id);
CREATE INDEX IF NOT EXISTS idx_interaction_sentiment ON Interactions(sentiment_label);

-- [표준 인스턴스 예시]
INSERT INTO Users (name, living_status) VALUES ('김철수', '1인 가구 직장인');
INSERT INTO Robots (user_id, name, personality_type) VALUES (1, '초코', '다정한');

-- 세션 시작 및 대화 저장
INSERT INTO ConversationSessions (user_id) VALUES (1);
INSERT INTO Interactions (
    session_id, robot_id, speaker_type, original_input, filtered_content, 
    filter_status, robot_response, sentiment_label, sentiment_score
) VALUES (
    1, 1, 'user', 
    '오늘 회사에서 진짜 짜증나는 일이 있었어!', 
    '오늘 회사에서 정말 속상하고 짜증이 났어.', 
    'passed', 
    '많이 힘드셨겠어요. 제가 어떤 도움을 드릴까요?', 
    'negative', -0.8
);

INSERT INTO SentimentDetails (interaction_id, emotion_type, intensity) VALUES (1, 'anger', 0.85);
