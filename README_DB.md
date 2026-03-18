# 🤖 MindMate Database 사용 설명서

본 데이터베이스는 1인 가구 사용자의 정서적 지원과 건강 관리를 돕는 AI 반려로봇 시스템인 **'MindMate'**의 핵심 정보를 관리합니다.

---

## 1. 데이터베이스 접속 및 확인
본 시스템은 **SQLite3**를 사용합니다.

### 접속 방법
```bash
sqlite3 mindmate.db
```

### 테이블 목록 확인
```sql
.tables
-- 결과: EmergencyContacts, HealthLogs, Interactions, Robots, Schedules, Users
```

---

## 2. 테이블 상세 정의 (Schema)

### ① Users (사용자 정보)
사용자의 기본 신상과 생활 특성을 저장합니다. AI가 대화의 맥락(Persona)을 설정할 때 참조합니다.
- `user_id`: 사용자 고유 식별자 (PK)
- `living_status`: 생활 형태 (예: 독거노인, 취업준비생, 직장인)
- `health_notes`: 특이 건강 사항 (예: 당뇨 주의, 수면 장애)

### ② Robots (반려로봇 정보)
사용자와 연결된 로봇의 상태와 성격 설정을 관리합니다.
- `personality_type`: 로봇의 말투와 대응 방식 결정 (예: 다정다감, 쾌활한, 이성적인)
- `battery_level`: 로봇 충전 필요 여부 모니터링

### ③ Schedules (일정 및 루틴)
1인 가구의 규칙적인 생활을 돕기 위한 알람 설정입니다.
- `category`: 일정 분류 (Medication: 약 복용, Meal: 식사, Exercise: 운동)
- `repeat_days`: 반복 요일 (DAILY 또는 MON,TUE 등)

### ④ HealthLogs (건강 및 정서 기록)
사용자의 기분과 활동량을 추적하여 이상 징후를 감지합니다.
- `mood_score`: 1(매우 나쁨) ~ 10(매우 좋음) 점수
- `sleep_hours`: 수면 시간

### ⑤ Interactions (대화 및 상호작용)
사용자와의 대화 내역을 감정 분석 결과와 함께 저장합니다.
- `sentiment_analysis`: 발화 감정 (positive, neutral, negative)
- `interaction_type`: 입력 방식 (voice, touch, gesture)

### ⑥ EmergencyContacts (비상 연락처)
위급 상황 발생 시(예: 장시간 활동 없음) 알림을 보낼 연락처입니다.
- `priority`: 연락 우선순위

---

## 3. 주요 활용 시나리오 (SQL 예시)

### 시나리오 A: 오늘의 약 복용 일정 확인
AI가 아침에 사용자가 먹어야 할 약이 무엇인지 파악할 때 사용합니다.
```sql
SELECT title, scheduled_time 
FROM Schedules 
WHERE user_id = 1 
  AND category = 'Medication' 
  AND (repeat_days = 'DAILY' OR repeat_days LIKE '%WED%'); -- 오늘이 수요일일 경우
```

### 시나리오 B: 이상 징후 감지 (부정적 감정 빈도)
최근 대화 중 '부정적(negative)' 감정이 3회 이상 연속될 경우 AI가 위로 모드에 진입합니다.
```sql
SELECT user_input, robot_response 
FROM Interactions 
WHERE sentiment_analysis = 'negative' 
ORDER BY created_at DESC 
LIMIT 5;
```

### 시나리오 C: 건강 리포트 생성
지난 일주일간의 수면 시간과 기분 점수 평균을 계산합니다.
```sql
SELECT AVG(sleep_hours) as avg_sleep, AVG(mood_score) as avg_mood
FROM HealthLogs
WHERE recorded_at >= date('now', '-7 days');
```

---

## 4. 데이터 유지 관리
- 새로운 대화 기록 추가 시: `INSERT INTO Interactions ...`
- 사용자의 건강 메모 수정 시: `UPDATE Users SET health_notes = '...' WHERE user_id = 1;`
