# MindMate 터치 디스플레이

코드 확인일: 2026-12-03. HTML/CSS/JavaScript 화면을 Python 음성 클라이언트의
[`src/ui_bridge.py`](../../../src/ui_bridge.py)가 제공한다. Pi의 Chromium에서 `http://127.0.0.1:8766/`으로 연다.
설치·장치 설정은 [Pi 안내](../../README.md), 부팅 자동실행은 [키오스크 안내](../README.md)를 따른다.

## 실제 연결

1. `raspberry_pi/run.sh`로 음성 클라이언트를 실행한다. Pi 프로필은 화면 연결이 기본 활성화된다.
2. `raspberry_pi/kiosk/chromium_kiosk.sh`를 실행하거나 자동실행을 설치한다.
3. 화면에서 `연결됨`을 확인한다. `호출어 대기 → 연결 중 → 듣는 중 → 응답 준비 중 → 말하는 중 → 대화 저장 중` 상태를 음성 프로그램이 보낸다.

- 현재 Pi는 사용자별 공통 기억을 사용하며 화면에서 캐릭터를 전환하지 않는다. `study`·`cooking` 식별자와 그림 자산은 이전 코드와의 호환용이며 기억 분리 기준이 아니다.
- 대기 중 대화 저장 ON·OFF와 JHJ 빈도(자주·가끔·필요할 때만)를 바꾼다. 대화 중에는 변경을 잠근다. 저장 설정과 확인한 빈도는 `settings/pi_kiosk.local.json`에 보관하고, 자동 선제개입 사용 시 빈도는 같은 계정의 서버 설정과 연동한다.
- 일반 기억의 P5 처리 상태와 대기 수, 음성 연결 상태, 자동 알림 대기 이유를 표시한다. 일정은 저장 대화 종료 직후 별도로 처리한다.
- 음성은 대화 시작 시 계정 설정을 읽어 Realtime 기본 음성 또는 Qwen 1.7B 외부 TTS를 사용한다. 이 화면에는 목소리 선택 버튼이 없다.
- 대기 중 카메라 미리보기와 수동 장면 분석을 조작한다. 미리보기는 기기 화면 표시이고, 장면 분석은 사진을 서버로 전송한다. 자동 분석을 사용하는 경우 미리보기를 꺼도 분석용 카메라가 계속 사용될 수 있다.
- 손동작·PIR 상태, 장면 판정 이유와 접힌 관찰 원문을 표시한다. 음성 프로그램이 `speaking` 상태를 보내는 동안 입 애니메이션을 표시한다.
- 연결이 끊기면 조작 버튼을 비활성화하고 자동으로 재연결한다. 다시 연결되면 음성 프로그램이 보낸 현재 상태를 표시한다.

기억 서버·TTS 연결 문제는 화면에 안내한다. 원문 대화, 기억 내용, 사용자 ID와 API 키는 화면 통신에 포함하지 않는다. 카메라 미리보기와 장면 분석의 관찰 원문은 해당 기능의 화면 데이터에 포함된다.

## PC에서 검증

실제 음성과 연결하려면 `.env`에 `MINDMATE_UI_ENABLED=true`를 설정하고 기존처럼 `src/main.py`를 실행한다.

마이크·API·DB 없이 통신과 화면만 확인하려면 프로젝트 루트에서:

```powershell
.venv/Scripts/python.exe tools/preview_kiosk.py
```

`http://127.0.0.1:8766/`에서 대화 상태가 순환한다. 이 도구는 기본 브리지의 상태 표시를 확인하는 용도이며 Pi 설정 저장·서버 빈도 연동·실제 기억 처리를 검증하지 않는다.
화면에 **연동 테스트 · 실제 대화가 아닌 상태 미리보기**를 표시한다.
실제 음성 프로그램을 실행하기 전에 Ctrl+C로 이 미리보기를 종료한다. 두 프로그램은 같은 포트를 사용한다.

정적 디자인만 확인하려면:

```bash
python -m http.server 8080 --directory raspberry_pi/kiosk/display
```

`http://localhost:8080/?demo=1`에서 예시 상태의 화면을 확인한다. 이 모드는 음성 프로그램에 연결하지 않으며 버튼으로 실제 설정이나 장치를 조작하지 않는다.

## 연결 규약

HTTP 화면과 WebSocket `/ws`는 같은 8766 포트를 쓴다. TTS 서버 주소는 별도 설정이다.
화면 서버는 `127.0.0.1`에서만 수신하고 WebSocket은 같은 로컬 출처의 브라우저만 허용한다.
외부 웹사이트·다른 기기의 브라우저에서 원격 제어하는 구성은 제공하지 않는다.

```json
{"type":"set_memory_enabled","enabled":false}
```

화면은 조작 요청을 전송하고 프로그램이 적용한 `state`를 받아 표시한다. Pi는 대기 상태에서만 위 저장 설정을 받는다.
다른 화면 명령은 `set_proactive_frequency`, `set_gesture_test`, `request_scene_analysis`다. 빈도 변경에는 서버에서 받은 `settings_version`을 함께 보낸다.
상태에는 `mode`, `notice`, `memory_enabled`, `memory_status`, `memory_pending_count`, `proactive_frequency`, `tts_model`, `tts_status`와 카메라·PIR·장면 분석 항목이 포함된다.
`character_id`와 `pending_character_id`는 호환 필드다. Pi 모드에서는 `set_character` 요청을 거부한다.

## 그림 교체

`assets/characters/<id>/`의 idle/blink/talk 이미지를 교체하고 `characters.js` 경로를 수정한다.
현재 화면은 `characters.js`에 등록된 첫 자산을 표시한다. 그림 교체는 기억 분리나 음성 선택을 변경하지 않는다.

## 과거 검증 기록

아래는 당시 확인 범위다. 이번 문서 갱신에서는 현재 코드만 대조했으며 실기기·API·DB 검사는 실행하지 않았다.

2026-09-27: 오프라인 테스트, 브라우저 선택·새로고침·연결 단절과 복구, 800×480 배치를 확인했다.
실제 Pi 터치·재부팅·오디오 장치·유료 음성 API·운영 기억 DB는 아직 함께 검증하지 않았다.
