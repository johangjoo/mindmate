# 🤖 MindMate Database 사용 설명서 (v1.2)

본 데이터베이스는 **LLM 기반 대화 정제 및 정밀 감정 분석**에 최적화된 설계를 따릅니다.

---

## 1. LLM 대화 처리 워크플로우

1.  **입력**: 사용자가 로봇에게 발화합니다 (`original_input`).
2.  **필터링**: LLM이 비속어, 개인정보 등을 필터링하여 정제합니다 (`filtered_content`).
3.  **분석**: LLM이 대화의 감정 라벨(`sentiment_label`)과 점수(`sentiment_score`), 그리고 상세 감정(`SentimentDetails`)을 추출합니다.
4.  **저장**: 분석된 모든 메타데이터를 DB에 기록하여 추후 사용자의 심리 상태 추적에 활용합니다.

---

## 2. 주요 테이블 가이드

### ① ConversationSessions (대화 세션)
단발성 대화가 아닌 하나의 주제로 이어지는 대화 묶음입니다. `session_summary`를 통해 전체 대화의 핵심을 LLM이 요약하여 저장할 수 있습니다.

### ② Interactions (정밀 대화 기록)
- `filter_status`: 'passed'(통과), 'flagged'(주의), 'blocked'(차단) 상태를 기록합니다.
- `sentiment_score`: -1.0(매우 부정)부터 1.0(매우 긍정)까지의 실수값으로 정량 분석이 가능합니다.
- `speaker_type`: 'user' 또는 'robot'으로 발화 주체를 구분합니다.

### ③ SentimentDetails (상세 감정 지표)
한 번의 대화에서 느껴지는 여러 감정(기쁨, 분노, 슬픔 등)을 개별적으로 저장하여 복합적인 감정 상태를 파악합니다.

---

## 3. 고급 쿼리 예시

### 시나리오: 사용자의 기분 변화 추이 확인 (최근 10회)
```sql
SELECT created_at, sentiment_score, filtered_content 
FROM Interactions 
WHERE session_id = 1 AND speaker_type = 'user'
ORDER BY created_at DESC 
LIMIT 10;
```

### 시나리오: 특정 감정(분노)이 높았던 대화 찾기
```sql
SELECT I.filtered_content, S.intensity
FROM Interactions I
JOIN SentimentDetails S ON I.interaction_id = S.interaction_id
WHERE S.emotion_type = 'anger' AND S.intensity > 0.7;
```

---

## 4. 데이터 유지 관리
- 모든 테이블은 **ON DELETE CASCADE** 제약 조건이 설정되어 있어, 사용자 삭제 시 관련 데이터가 일괄 정리됩니다.
- 성능 향상을 위해 세션 ID와 감정 라벨에 대한 **Index**가 생성되어 있습니다.
