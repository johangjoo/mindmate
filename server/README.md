# MindMate 서버

## 로컬 설치

프로젝트 루트에서 Python 3.12.10 기준으로 가상환경을 만들고 의존성을 설치한다. PostgreSQL과 pgvector는 별도로 준비한다. 새 데이터베이스에서 처음 시작할 때는 서버가 사용하는 DB 계정으로 `vector` 확장을 만들 수 있거나, 관리자가 미리 확장을 설치해야 한다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

루트의 `.env.example`을 참고해 로컬 `.env`를 만든다. 파일이 이미 있으면 기존 값을 보존한다. 실제 비밀번호와 API 키는 저장소에 커밋하지 않는다.

| 설정 | 용도 |
|---|---|
| `DATABASE_URL` | 사용할 PostgreSQL 연결 문자열. 미지정 시 로컬 `mindmate` DB에 시스템 기본 인증으로 접속한다. |
| `MINDMATE_AUTO_MIGRATE` | 기본값은 `true`. 서버가 시작될 때마다 [schema.sql](schema.sql)과 [001~015 마이그레이션](migrations/)을 순서대로 실행한다. |
| `OPENAI_API_KEY` | 외부 모델 요청이 필요한 기능에서 사용한다. 요청 비용이 발생할 수 있다. |
| `MINDMATE_INFERENCE_USERS` | 개인 음성 및 추론 중계 접근을 허용할 계정 ID를 쉼표로 구분한다. 기본은 미허용이다. |
| `MINDMATE_TASK_NOTICES_ENABLED` | 기한 경과 알림 처리기를 사용하려면 `true`로 설정한다. 기본값은 `false`다. |

**기존 DB에 연결하기 전에 백업과 마이그레이션 내용을 확인한다.** 자동 적용은 테이블 생성 외에도 기존 열 삭제와 행 갱신을 포함한다. 운영 DB에서 자동 적용을 끄려면 시작 전에 `MINDMATE_AUTO_MIGRATE=false`를 설정하고 최신 스키마를 별도로 적용한다. 이 설정을 끄더라도 API 호출은 DB에 기록할 수 있다.

```powershell
.\.venv\Scripts\python.exe -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

위 명령은 PC 내부에서만 접속할 수 있다. [API 명세](http://127.0.0.1:8000/docs)와 [DB 연결 상태](http://127.0.0.1:8000/health/db)를 확인한다. 기기에서 접속할 때는 접근을 제한한 HTTPS 중계 주소를 클라이언트의 `MINDMATE_SERVER_URL`로 지정한다.

## 계정과 연결

1. 로컬 API 명세에서 `POST /users`를 호출한다. 최소 요청 본문은 `{"user_name":"테스트 사용자"}`다. 이 호출은 실제 DB에 계정을 생성한다.
2. 응답의 `user_id`와 `api_key`를 해당 클라이언트의 `MINDMATE_USER_ID`, `MINDMATE_API_KEY`로 설정한다. 생성된 키는 다시 조회할 수 없다. 계정별 API는 `X-API-Key` 헤더를 사용한다.
3. 계정 생성 및 테스트 파일 불러오기 경로를 외부에 공개하지 않는다. 테스트 데이터 파일은 필수가 아니다. 캐릭터 기억 시드 도구를 쓸 때는 직접 만든 별도 자료의 위치를 `--fixture`로 지정한다. 로컬 테스트 파일이 없으면 `POST /users/import-test-file`은 404를 반환한다.

## 기능별 범위

| 기능 | 동작 |
|---|---|
| 기억·일정 | 원문 세션은 저장 설정에 따라 기록된다. 일정 처리는 일반 기억 정리 주기와 분리된다. 일괄 재추출과 캐시 재생성은 DB를 변경한다. |
| 지시사항·PDF | 계정의 `instructions`에서 지시사항과 문서 적용 범위를 관리한다. 문서 전용 범위는 개인 기억·일정 조회와 공개 웹 검색을 제한한다. |
| 공개 웹 검색 | `POST /users/{user_id}/web-search`는 필터를 통과한 공개 검색어를 외부 모델에 전달한다. 기억팩이나 첨부 문서를 자동으로 보내지 않는다. 검색어에 개인정보를 넣지 않는다. 모델은 `MINDMATE_WEB_SEARCH_MODEL`로 선택한다. |
| 답변 언어 | `GET` 및 `PUT /users/{user_id}/response-language`로 `ko`, `ja`, `en`, `zh`, `auto` 중 하나를 선택한다. 갱신 요청에는 `expected_version`을 포함한다. 버전 충돌 시 409가 반환된다. |
| 호출어 | `POST /users/{user_id}/wake-phrases/sync`는 이름과 호출어 후보를 동기화한다. 새 후보 생성 시 한글 로봇 이름을 모델에 보낼 수 있다. 기기는 `ready` 상태에서만 후보를 합친다. |
| 캐릭터·음성 | 사진을 이용한 캐릭터 생성과 음성 등록은 선택 기능이다. 사진·음성·문서·참조 파일은 공개본에 포함하지 않는다. |

## 선택 실행 환경

- 음성을 로컬에서 변환·전사하려면 FFmpeg, whisper.cpp 실행 파일, Whisper 모델을 따로 설치한다. `MINDMATE_VOICE_FFMPEG`, `MINDMATE_VOICE_WHISPER`, `MINDMATE_VOICE_WHISPER_MODEL`에 각 파일의 전체 경로를 지정한다. FFmpeg는 시스템 PATH에서도 찾는다.
- TTS·VLM 중계는 별도 처리기가 필요하다. `MINDMATE_INTERNAL_TTS_URL`, `MINDMATE_INTERNAL_VLM_URL`과 인증 파일 경로는 각 설치 환경에 설정한다. 인증 파일과 사용자별 생성 결과는 배포 대상에서 제외한다.
- 전시 일정 재설정 기능은 `MINDMATE_EXHIBITION_USER_ID`로 지정한 계정에만 제공된다. 공유 서버에서는 별도 시험 계정으로 검증한다.

## 로컬 PostgreSQL과 초기 데이터

`docker-compose.postgres.yml`은 로컬 루프백에서 PostgreSQL을 제공한다. 비공개 `.env`에 빈칸이 아닌 `POSTGRES_PASSWORD`를 지정한다. `DATABASE_URL`에는 같은 비밀번호를 URL 인코딩하여 `postgresql://mindmate:<인코딩한 비밀번호>@localhost:5432/mindmate` 형식으로 지정한다. 기존 볼륨의 비밀번호는 환경 변수 변경으로 갱신되지 않는다.

개인 데이터와 초기 데이터 JSON은 배포하지 않는다. `server/fixtures/`를 사용하는 선택적 데이터 입력 도구는 별도로 허가된 시험 자료를 준비한 격리 DB에서만 사용한다. 일반 서버 시작에 이 자료는 필요하지 않다. 전시 앱과 연결할 서버에서는 전시 계정 ID를 앱과 동일하게 지정한다.
