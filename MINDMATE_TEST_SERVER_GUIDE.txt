Mindmate 테스트 서버 안내

테스트 서버 주소
- https://mindmate.brewertranslator.cloud

Swagger 문서
- https://mindmate.brewertranslator.cloud/docs

이 서버에서 할 수 있는 것
- 사용자 생성
- 사용자 목록 조회
- 특정 사용자 정보 조회
- 날짜별 대화 원문 저장
- 날짜별 대화 원문 조회
- 날짜별 diary 저장
- 날짜별 diary 조회
- 날짜별 task 저장
- 날짜별 task 조회
- 사용자 기준 통합 조회

현재 데이터 구조
- users: 사용자 기본 정보
- interactions: user_id + interaction_date 기준으로 하루 원문을 conversation_text에 누적 저장
- diaries: user_id + diary_date 기준으로 하루 diary를 diary_text에 누적 저장
- tasks: user_id + task_date 기준으로 하루 task를 task_text에 누적 저장

기본 테스트 순서
1. POST /users 로 사용자 생성
2. 응답에서 user_id 복사
3. POST /users/{user_id}/ingest-text 로 대화 원문 저장
4. POST /users/{user_id}/diaries 로 diary 저장
5. POST /users/{user_id}/tasks 로 task 저장
6. GET /users/{user_id}/context 로 저장 결과 확인

사용자 생성 예시
POST /users

{
  "user_name": "테스트 사용자",
  "age": 30,
  "birth_date": "1995-01-01",
  "persona": "친절하고 짧게 답변",
  "robot_name": "마음이",
  "job": "개발자",
  "living_info": "1인 가구",
  "location": "서울"
}

대화 원문 저장 예시
POST /users/{user_id}/ingest-text

{
  "interaction_date": "2026-04-08",
  "raw_text": "오늘 회의가 있었고 저녁에는 쉬고 싶다."
}

diary 저장 예시
POST /users/{user_id}/diaries

{
  "diary_date": "2026-04-08",
  "diary_text": "오늘은 회의가 있었고 저녁에는 집에서 쉬었다."
}

task 저장 예시
POST /users/{user_id}/tasks

{
  "task_date": "2026-04-08",
  "task_text": "저녁 7시에 엄마에게 전화하기"
}

조회 예시
- GET /users
- GET /users/{user_id}
- GET /users/{user_id}/interactions?interaction_date=2026-04-08
- GET /users/{user_id}/diaries?diary_date=2026-04-08
- GET /users/{user_id}/tasks?task_date=2026-04-08
- GET /users/{user_id}/context

주의사항
- 이 서버는 테스트용입니다.
- 민감한 개인정보나 실제 비밀번호는 입력하지 마세요.
- 서버는 로컬 PC에서 실행 중이므로 PC가 꺼지거나 서버가 내려가면 접속이 끊길 수 있습니다.
- Swagger 문서 화면에서 직접 API를 실행할 수 있습니다.
