# mindmate

로컬 PC에서 OpenAI Realtime API 음성 구조를 먼저 검증하기 위한 Mindmate 프로토타입입니다.

## 현재 구조

- 프로그램 시작 시 Realtime 세션에 초기설정을 한 번만 적용합니다.
- 초기설정은 프로젝트 내부의 `settings/assistant_profile.json`에서 읽습니다.
- 비밀키는 `.env`에서 읽습니다.
- 프로그램을 다시 실행해도 같은 캐릭터/음성/언어/오디오 설정으로 시작합니다.

## 설정 파일 역할

- `.env`
  - API 키와 같이 Git에 올리면 안 되는 비밀값
- `settings/assistant_profile.json`
  - 캐릭터 이름
  - 말투/응답 지시문
  - 전사 언어
  - 전사 프롬프트
  - 음성 종류
  - 샘플레이트와 청크 길이

즉, 캐릭터 초기설정을 바꾸고 싶으면 `.env`가 아니라 `settings/assistant_profile.json`을 수정하면 됩니다.

## 실행 방법

```powershell
cd C:\Mindmate
.\.venv\Scripts\Activate.ps1
python .\src\main.py
```

## 주요 파일

```text
settings/
  assistant_profile.json
src/
  audio/
    contracts.py
    sounddevice_io.py
  config.py
  console_session.py
  main.py
  realtime_client.py
```

## 동작 방식

1. `src/config.py`가 `.env`와 `settings/assistant_profile.json`을 읽습니다.
2. `src/main.py`가 설정을 바탕으로 Realtime 클라이언트와 오디오 입출력 계층을 만듭니다.
3. `src/realtime_client.py`가 연결 직후 `session.update`를 한 번 보내 초기설정을 적용합니다.
4. 이후 같은 실행 안에서는 그 세션 설정이 계속 유지됩니다.

## 참고 문서

- [Realtime WebSocket guide](https://platform.openai.com/docs/guides/realtime-websocket)
- [Realtime conversations guide](https://developers.openai.com/api/docs/guides/realtime-conversations)
- [Realtime API reference](https://developers.openai.com/api/reference/resources/realtime)
