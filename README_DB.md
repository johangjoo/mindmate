# 🤖 MindMate Database 사용 설명서 (v1.1)

본 데이터베이스는 1인 가구 사용자의 정서적 지원과 건강 관리를 돕는 AI 반려로봇 시스템인 **'MindMate'**의 핵심 정보를 관리합니다.

---

## 1. 데이터베이스 접속 및 확인
본 시스템은 **SQLite3**를 사용합니다.

### 접속 방법
```bash
sqlite3 mindmate.db
```

### 필수 설정
외래 키 제약 조건(FK Constraint)을 활성화하려면 세션 시작 시 아래 명령어를 실행해야 합니다.
```sql
PRAGMA foreign_keys = ON;
```

---

## 2. 테이블 설계 원칙 (PK & FK)

### 🔑 기본 키 (Primary Key)
- 모든 테이블은 고유 식별자로 `INTEGER PRIMARY KEY AUTOINCREMENT`를 사용합니다.

### 🔗 외래 키 및 무결성 (Foreign Key & Integrity)
- **ON DELETE CASCADE**: 사용자가 시스템에서 삭제(탈퇴)될 경우, 해당 사용자와 관련된 로봇 정보, 일정, 로그, 상호작용 기록, 비상 연락처가 **자동으로 삭제**되도록 설계되었습니다.
- **1인 1로봇 원칙**: `Robots` 테이블의 `user_id`에는 `UNIQUE` 제약이 있어, 한 명의 사용자가 여러 대의 로봇을 중복 등록하는 것을 방지합니다.

---

## 3. 테이블 상세 정의

### ① Users (사용자 정보)
사용자의 기본 신상과 생활 특성을 저장합니다. AI가 대화의 맥락(Persona)을 설정할 때 참조합니다.

### ② Robots (반려로봇 정보)
- `user_id`: (FK, UNIQUE) 특정 사용자에게 귀속된 유일한 로봇임을 보장합니다.
- `personality_type`: 로봇의 말투와 성향 설정.

### ③ Schedules (일정 및 루틴)
- `user_id`: (FK) 일정의 소유자.
- `repeat_days`: 'DAILY' 또는 'MON,WED' 형식으로 저장.

### ④ HealthLogs (건강 및 정서 기록)
- `user_id`: (FK) 기록의 대상자.
- `mood_score`: 1~10점 사이의 수치 데이터.

### ⑤ Interactions (대화 및 상호작용)
- `robot_id`: (FK) 사용자와 대화한 로봇 식별.
- `sentiment_analysis`: 대화 내용의 감정 분석 결과 (positive/neutral/negative).

### ⑥ EmergencyContacts (비상 연락처)
- `user_id`: (FK) 위급 상황 시 연락할 대상자가 속한 사용자.

---

## 4. 데이터 유지 관리 팁

### 데이터 삭제 시 주의사항
사용자(`Users`) 테이블에서 특정 행을 삭제하면, **연관된 모든 테이블의 데이터가 자동으로 함께 삭제**됩니다. 
```sql
-- 사용자 1번을 삭제하면 Robots, Schedules 등의 1번 데이터도 모두 삭제됨
DELETE FROM Users WHERE user_id = 1; 
```

### 제약 조건 확인 예시
동일한 `user_id`로 로봇을 두 번 등록하려고 하면 에러가 발생합니다.
```sql
-- 에러 발생 (UNIQUE constraint failed: Robots.user_id)
INSERT INTO Robots (user_id, name) VALUES (1, '중복로봇');
```
