# 서버 주소와 엔드포인트

## 주소 설정

| 설정 | 기본값/예시 | 코드 |
|---|---|---|
| MINDMATE_SERVER_URL | http://127.0.0.1:8000 | src/config.py, 로컬 .env |
| MINDMATE_TTS_SERVER_URL | http://127.0.0.1:8765 | src/config.py |

실제 접속 대상은 `.env` 및 프로세스 환경 변수를 확인한다. 로컬 서버를 켜는 것만으로 원격 주소 설정이 바뀌지 않는다.
기억 서버의 브라우저 API 문서는 `http://127.0.0.1:8000/docs`이다.
별도 개발 스크립트 tools/run_memory_server_local.ps1의 기본 포트는 8001이다.

## 기억 API

정의: [server/main.py](../server/main.py). 전체 목록: [server/README.md](../server/README.md#endpoints).
호출: [src/memory_server_client.py](../src/memory_server_client.py), 상세 검색 도구: [src/tools.py](../src/tools.py).

| 메서드 | 경로 | 용도 |
|---|---|---|
| GET | /health | 프로세스 상태 |
| GET | /health/db | DB 상태 |
| POST / GET | /users | 사용자 생성 / 목록 |
| GET | /users/{user_id} | 사용자 조회 |
| POST / GET | /users/{user_id}/sessions | 대화 저장 / 목록 |
| POST | /users/{user_id}/sessions/{session_id}/extract | 기억 추출 |
| POST | /users/{user_id}/extract-all | 일괄 추출 |
| GET | /users/{user_id}/facts | 기억 목록 |
| GET | /users/{user_id}/facts/search | 기억 검색 |
| POST | /users/{user_id}/recall-detail | 대화 중 상세 기억 검색 |
| GET | /users/{user_id}/characters/{character_id}/memory-pack | 캐릭터별 기억 묶음 |

인증이 필요한 경로는 `X-API-Key` 헤더를 사용한다. 폐기된 MongoDB 시절 엔드포인트를 새 클라이언트에서 사용하지 않는다.

## CosyVoice API

정의: [tts_server.py](../tts_experiments/cosyvoice3/tts_server.py). 호출: [tts_client.py](../src/tts_client.py).

- GET /health: 모델 준비 후 status=ready.
- POST /v1/tts: JSON `{"text":"안녕하세요","character_id":"study"}`를 입력하고 PCM16 오디오 스트림을 반환.
- 샘플레이트는 X-Sample-Rate 헤더로 전달한다.

현재 TTS는 기본적으로 loopback에 바인딩한다. 외부 노출용 인증 계층이 없으므로 배포 구성은 별도로 설계한다.
