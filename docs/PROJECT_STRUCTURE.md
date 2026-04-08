# Project Structure

## Top-level folders

- `src/`
  - 음성 클라이언트 코드
  - wakeword, 오디오 입력, Realtime 연결 담당
- `server/`
  - MongoDB 기반 FastAPI 서버
  - `users`, `interactions`, `diaries`, `tasks` 관리
- `settings/`
  - 실행 설정 파일
- `scripts/`
  - 보조 실행 스크립트
- `docs/`
  - 프로젝트 문서
- `models/`
  - 로컬 모델 파일
- `outputs/`
  - 실행 산출물
- `outputs_live/`
  - 실시간 실행 산출물

## Runtime split

1. 음성 클라이언트
   - 시작점: `src/main.py`
   - 역할: wakeword 감지, 마이크 입력, Realtime 세션 처리

2. 메모리 서버
   - 시작점: `server/main.py`
   - 역할: 사용자 정보 저장, 날짜별 원문 저장, 날짜별 task 저장

## Data collections

- `users`
  - 사용자 기본 정보
- `interactions`
  - `user_id + interaction_date` 기준 하루 원문 저장
- `diaries`
  - `user_id + diary_date` 기준 하루 diary 저장
- `tasks`
  - `user_id + task_date` 기준 하루 task 저장
