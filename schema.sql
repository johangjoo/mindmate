-- 1인 가구 AI 반려로봇 'MindMate' 데이터베이스 스키마 (v1.1)

-- 1. 사용자 정보 (Users)
CREATE TABLE IF NOT EXISTS Users (
    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    birth_date DATE,
    address TEXT,
    living_status TEXT, -- 예: 독거노인, 직장인 등
    health_notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. 로봇 정보 (Robots)
-- 사용자 1명당 로봇 1대를 원칙으로 하여 user_id에 UNIQUE 제약 추가
CREATE TABLE IF NOT EXISTS Robots (
    robot_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE,
    name TEXT DEFAULT 'MindMate',
    model_version TEXT,
    personality_type TEXT, -- 예: 다정한, 활기찬, 차분한
    battery_level INTEGER DEFAULT 100,
    status TEXT DEFAULT 'active',
    FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
);

-- 3. 일상 일정 및 루틴 (Schedules)
CREATE TABLE IF NOT EXISTS Schedules (
    schedule_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    scheduled_time TIME NOT NULL,
    repeat_days TEXT, -- 예: 'MON,WED,FRI', 'DAILY'
    is_completed BOOLEAN DEFAULT FALSE,
    category TEXT, -- 예: Medication, Meal, Exercise
    FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
);

-- 4. 건강 및 정서 로그 (HealthLogs)
CREATE TABLE IF NOT EXISTS HealthLogs (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    mood_score INTEGER, -- 1 to 10
    sleep_hours REAL,
    activity_steps INTEGER,
    physical_condition TEXT,
    recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
);

-- 5. 상호작용 기록 (Interactions)
CREATE TABLE IF NOT EXISTS Interactions (
    interaction_id INTEGER PRIMARY KEY AUTOINCREMENT,
    robot_id INTEGER NOT NULL,
    user_input TEXT,
    robot_response TEXT,
    sentiment_analysis TEXT, -- positive, neutral, negative
    interaction_type TEXT DEFAULT 'voice', -- voice, touch, gesture
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (robot_id) REFERENCES Robots(robot_id) ON DELETE CASCADE
);

-- 6. 비상 연락처 (EmergencyContacts)
CREATE TABLE IF NOT EXISTS EmergencyContacts (
    contact_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    relationship TEXT,
    phone_number TEXT NOT NULL,
    priority INTEGER,
    FOREIGN KEY (user_id) REFERENCES Users(user_id) ON DELETE CASCADE
);

-- 샘플 데이터 삽입 (Instance Creation)

-- 사용자 등록
INSERT INTO Users (name, birth_date, living_status, health_notes)
VALUES ('김철수', '1985-05-20', '1인 가구 직장인', '고혈압 주의, 비타민D 부족');

-- 로봇 설정 (사용자 ID 1번 연결)
INSERT INTO Robots (user_id, name, model_version, personality_type)
VALUES (1, '초코', 'MM-v2.0', '다정하고 세심한');

-- 일정 등록
INSERT INTO Schedules (user_id, title, scheduled_time, repeat_days, category)
VALUES 
(1, '아침 약 복용', '08:30:00', 'DAILY', 'Medication'),
(1, '가벼운 산책', '19:00:00', 'MON,WED,FRI', 'Exercise');

-- 건강 로그
INSERT INTO HealthLogs (user_id, mood_score, sleep_hours, activity_steps, physical_condition)
VALUES (1, 8, 7.5, 8500, '컨디션 좋음');

-- 상호작용 기록
INSERT INTO Interactions (robot_id, user_input, robot_response, sentiment_analysis)
VALUES (1, '오늘 회사에서 좀 힘들었어.', '고생 많았어요. 따뜻한 차 한 잔 어때요? 제가 잔잔한 음악을 틀어드릴까요?', 'negative');

-- 비상 연락처
INSERT INTO EmergencyContacts (user_id, name, relationship, phone_number, priority)
VALUES (1, '김영희', '동생', '010-1234-5678', 1);
