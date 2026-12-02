# MindMate API 서버

FastAPI·PostgreSQL·pgvector를 사용한다. 사용자 키 인증 뒤 기억·일정·프로필·등록 음성을 관리하고 PC의 TTS/VLM 및 외부 음성 API를 중계한다.

## 기억과 일정

현재 기억 단위는 캐릭터별 분리가 아닌 사용자별 공통 기억이다. 기존 character URL은 호환용이며 새 클라이언트는 `/users/{user_id}/memory-pack`을 사용한다. 저장한 대화의 일정 변경을 먼저 반영하고 일반 사실은5세션 단위로 정리한다. 원문 ACK·일정 처리·일반 기억 정리 상태를 구분한다.

`memory_pending.py`·`memory_batch.py`가 대기 원문과 P5를, `task_processing.py`·`task_extractor.py`가 일정 즉시 처리를 담당한다. `edit_api.py`는 기억/일정 관리, `task_notices.py`·`task_notice_worker.py`·`web_push.py`는 전달과 푸시를 담당한다. [기억 기준](../docs/기억/2026-09-21_기억시스템연구_구조와작업인계.md)

## 음성·추론

- `voice_api.py`·`voice_profiles.py`·`voice_transcription.py`: 녹음 등록·전사·목소리 선택. 실제 녹음과 전사는 로컬 데이터다.
- `inference_api.py`: 인증된 TTS/VLM 접근. TTS 엔진은 CosyVoice3, Qwen3-TTS Base0.6B/1.7B다.
- `pilot_realtime.py`: Realtime2.1의 사용자 권한·시작 한도.
- `live_proxy.py`: Live1.1 중계, 고정 모델/정식 도구, 사용자별 권한·한도. 프로젝트 키는 서버에 둔다.
- `live_voices.py`: 설명 기반 음성 생성·조회·삭제. UUID와 원문을 보존하며 같은 요청은 재생성하지 않는다. 사용자당 미삭제/불확정 포함5개, 동시 생성1개다. 본인 소유 ready 음성만 Live에서 사용할 수 있다.

Live 생성·삭제 결과가 불확정이면 상태를 확인한다. HTTP 재시도만으로 새 음성을 만들거나 삭제 성공으로 처리하지 않는다. 파일 메타데이터의 기본 위치는 `outputs/user-live-voices`; 비공개 자산이며 Git에 포함하지 않는다.

## 실행

루트 `.env.example`로부터 환경을 준비하고 의존성을 설치한다. 개발 실행 예시는 다음과 같다.

```powershell
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000 --ws-max-size 1048576
```

실제 서버 시작은 DB에 접근한다. 기본 자동 마이그레이션은 `schema.sql`과 `migrations/*.sql`을 실행하므로 기존 DB에서는 백업·적용 범위를 확인한다. `MINDMATE_AUTO_MIGRATE=false`는 마이그레이션만 끄며 DB 연결을 차단하는 옵션은 아니다. `start_pc_server.cmd`는 API뿐 아니라 설정된 PC 서비스와 WSL음성 서비스를 관리하는 운영 실행기다.

공개 접근은 HTTPS/WSS와 사용자별 키 설정이 필요하다. 모델키·기기키·푸시개인키·실제DB를 저장소에 넣지 않는다. 푸시 등록·모델 호출·마이그레이션은 읽기 전용 상태 확인과 구분한다.
