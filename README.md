# MindMate

본 프로젝트는 캡스톤 프로젝트용 Realtime API 실험 코드와 tool 구현을 위한 프로토타입 뼈대를 모아둔 Python 프로젝트입니다. 일정 관리, 기억 저장, 감정 분석 tool을 공통으로 사용하고, 텍스트 대화와 음성 대화용 실행 스크립트는 `tests` 폴더 안에 정리되어 있습니다.

## 구조

```text
mindmate/
├─ app/
│  └─ tools/
│     ├─ base.py
│     ├─ emotion_tool.py
│     ├─ memory_tool.py
│     ├─ registry.py
│     └─ schedule_tool.py
├─ tests/
│  ├─ __init__.py
│  ├─ chat_realtime.py
│  ├─ test_tools.py
│  └─ voice_realtime.py
├─ .env
├─ chat_realtime.py
├─ voice_realtime.py
└─ README.md
```

## 파일 안내

- `app/tools/` : 일정, 기억, 감정 분석 tool 구현
- `tests/chat_realtime.py` : 텍스트 Realtime 데모 실행 파일
- `tests/voice_realtime.py` : 마이크와 스피커를 사용하는 음성 Realtime 데모 실행 파일
- `tests/test_tools.py` : tool 단위 테스트
- `chat_realtime.py` : 기존 실행 경로를 유지하는 호환 진입점
- `voice_realtime.py` : 기존 실행 경로를 유지하는 호환 진입점

## 준비

`.env` 파일에 OpenAI 설정을 넣습니다.

```env
OPENAI_API_KEY=your_api_key_here
OPENAI_REALTIME_MODEL=gpt-realtime
```

음성 데모까지 사용할 경우 필요한 패키지도 설치합니다.

```bash
pip install websocket-client sounddevice numpy
```

## 실행

텍스트 Realtime 대화:

```bash
python tests/chat_realtime.py
```

또는 기존 호환 경로:

```bash
python chat_realtime.py
```

음성 Realtime 대화:

```bash
python tests/voice_realtime.py
```

또는 기존 호환 경로:

```bash
python voice_realtime.py
```

음성 모드는 `Enter`로 녹음을 시작하고, 다시 `Enter`로 녹음을 끝냅니다. 종료 명령은 `q`, `quit`, `exit`입니다.

## 테스트

```bash
python -m unittest discover -s tests
```

## 참고

- 두 Realtime 실행 파일은 모두 프로젝트 루트의 `.env`를 읽습니다.
- `tests` 폴더로 이동해도 `app.tools` import가 깨지지 않도록 경로 보정을 포함해 두었습니다.
- 루트의 `chat_realtime.py`, `voice_realtime.py`는 기존 명령어를 유지하기 위한 얇은 래퍼입니다.
