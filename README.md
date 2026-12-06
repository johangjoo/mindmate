# MindMate

MindMate는 Realtime 대화, Task·Memory, 상황에 따른 선제 알림을 연결하는 Python 연구·개발 프로젝트입니다. V1은 단일 사진의 집안 상황 규칙, V2는 여러 사진의 활동·휴식 변화를 사용합니다. 두 버전은 같은 서버 Task에서 알림 시각이 지난 항목을 중요도 순으로 골라 쉬는 시점에 직접 알립니다.

**현재는 개발 단계입니다.** 이전 허락 질문 경로의 장치 연결은 확인했지만, 새 직접 발화와 후속 음성 대화는 실제 사용자 통합 시험이 필요합니다. 행동 전환 후 5초 이내 발화를 달성했다고 주장하지 않습니다. 모델 판단은 시각적 가설이며 사용자의 실제 의도를 확정하지 않습니다.

## 기능과 실행 경로

| 기능 | 저장소 루트에서 실행 | 상태 |
|---|---|---|
| Realtime 콘솔, 기억·Task, 캘린더·날씨 | `python main.py` | 키보드 입력과 서버 응답 처리. 기본 콘솔에는 마이크·스피커 연결 없음 |
| V1 규칙 기반 일정 알림 | `python main.py --proactive-v1` | 단일 사진 → WORK/REST 규칙 → 서버 future_tasks → 직접 음성 |
| 기존 VLM 선제 알림 | `python main.py --proactive` | 별도 GPU 관측·누적 휴식 근거·허락 질문 |
| V2 Visual Intent | `python main.py --visual-intent` | 과거·현재 세 이미지의 단일 Qwen 판단과 실제 음성 경로 |
| V2 상시 기기(Raspberry Pi + GPU PC) | 기기 `python -m proactive_v2.device_runtime`, GPU PC `python -m proactive_v2.visual_intent_server` | PIR 재실 게이트, 원격 GPU 추론. 실기기 검증 전 |
| V3 강도 비교 GUI | `python -m proactive_v3.gui` | 장비 없는 모의 테스트, 카메라 점수·근거, 동일 관측의 저·중·고 비교 |
| V3 상시 기기 | `python -m proactive_v3.device_runtime --proactive-level medium` | 실제 Task, 선택 강도와 재생 직전 검사, 기존 전달 이력 공유 |
| V3.5 여가 중 알림 | `python v3.5/run.py web` | `v3.5/`만 복사해 기기와 GPU 서버에 설치 가능. [프롬프트·실행 방법](v3.5/README.md) · [실기기 이식과 인계](v3.5/DEPLOYMENT.md) |
| 허락 기반 Agent 합성 데모/GUI | `python -m proactive_v1 --demo` | 합성 센서·응답·출력. 실제 사용자 검증 아님 |

콘솔은 `--agent study`와 `--agent chef`를 지원합니다. 기억 검색·Task 작성, Google Calendar 일정 관리, Open-Meteo 날씨 도구가 연결되어 있습니다. Calendar·Memory는 각각의 인증과 외부 서비스가 필요합니다.

## 시스템 구조

```mermaid
flowchart LR
    User[콘솔 텍스트] --> Main[main.py / RealtimeClient]
    Main <--> RT[OpenAI Realtime API]
    RT --> Handlers[이벤트와 도구 핸들러]
    Handlers --> Memory[외부 Memory HTTP API]
    Handlers --> Calendar[Google Calendar]
    Handlers --> Weather[Open-Meteo]
    Sensors[LaptopSensors 카메라·마이크] --> Frames[최근 프레임 버퍼]
    Frames --> Worker[별도 GPU worker / Qwen3-VL-4B]
    Worker --> Bridge[VisualIntentBridge]
    Memory --> Agent[ProactiveAgent / Task·안전 검사]
    Bridge --> Agent
    Agent --> Voice[LaptopVoice / 직접 발화·후속 대화·ACK]
    Voice <--> RT
    Voice --> Speaker[스피커 / 재생 완료 ACK]
```

`main.py`는 WebSocket 연결과 콘솔, `handlers/`는 응답과 tool 호출을 담당합니다. Task·Memory는 `db/remote_memory_helper.py`의 HTTP 클라이언트로 외부 서버와 연동됩니다. **이 저장소에는 FastAPI Memory 서버 구현이나 서버 DB 배포 구성이 없습니다.** Proactive Agent의 로컬 SQLite는 서버 DB와 별개이며 전달·중복 방지 이력을 보관합니다.

## V1 규칙 기반 일정 알림

현재 사진에서 컴퓨터 앞 착석은 WORK, 침대에 누움은 REST로 분류합니다. REST일 때 알릴 시점이 된 Task를 바로 읽습니다. 기본값은 일정 시각부터 당일 안에, 날짜만 있으면 당일 휴식 시점이며 별도 사전 알림 시각도 지정할 수 있습니다. 완료·취소·날짜 미정은 제외하고 재생 전에 서버를 다시 조회합니다. [상황 규칙](docs/proactive-v1.md), [공통 알림 정책·설정](docs/task-reminders.md)을 참고하세요.

## V2 Visual Intent

1. 기존 LaptopSensors가 카메라를 계속 수집합니다.
2. 기본 T−10/T−5/T의 세 이미지를 실제 캡처 시각으로 선택합니다.
3. 별도 GPU worker의 **Qwen3-VL-4B-Instruct / NF4 4-bit**가 `past`, `now`, `intent`, `decision`, `reason` JSON을 생성합니다.
4. Bridge와 ProactiveAgent가 Task, 사람 존재, 발화·대화, DND, 관측 최신성, 쿨다운과 중복을 검사합니다.
5. V1과 같은 Task 정책으로 중요도→알림 시각 순서의 한 건을 직접 발화하고 실제 출력 완료 ACK를 기록합니다. 사용자가 답하면 같은 LaptopVoice 연결로 후속 대화를 처리합니다.

활동 의미 판단에는 Qwen 하나를 사용합니다. 기존 사람 존재 센서는 보조 안전 검사이며, 기존 하드웨어 어댑터는 `proactive/app/hardware.py`에 남겨 import 호환성을 유지합니다. `--visual-intent-permission`을 추가하면 기존 허락 질문·YES/NO 실험 경로를 사용할 수 있습니다. 직접 모드는 질문을 사전 생성하거나 가짜 YES를 만들지 않습니다.

현재 한계는 장면 변화의 반복 보류, 추론 지연, 활동·휴식의 오판, 실제 음성 YES 누락입니다. 활동 중 오개입률이나 시선에 독립적인 휴식 인식률은 충분한 정답 라벨로 검증되지 않았습니다. [상세 구조와 검증 한계](docs/visual-intent.md)를 참고하세요.

V2 코드·설정·테스트는 `proactive_v2/`에 모여 있습니다. 기기/GPU PC 역할, 실행 경로, 발화를 막는 조건과 V1 공용 코드 의존성은 [Proactive V2 README](proactive_v2/README.md)를 참고하세요.

## Proactive V3 직접 시험하기

웹에서 시험하려면 PowerShell에서 `Set-Location 'D:\Mind\mindmate'; .\venv\Scripts\python.exe -m proactive_v3.web`를 실행하세요. 브라우저의 **카메라 시작** 버튼으로 관측을 시작하고, 마지막 장면의 점수와 근거를 보면서 저·중·고를 비교할 수 있습니다. [웹 테스트 실행 안내](proactive_v3/README.md)

Windows PowerShell에서 다음 한 줄을 실행합니다. 모의 테스트에는 Tkinter가 포함된 Python 3.10 이상만 필요합니다.

```powershell
Set-Location 'D:\Mind\mindmate'; python -m proactive_v3.gui
```

**장비 없이 비교하기.** 첫 화면은 점수 `0.72`, `CASUAL`, Task 있음입니다. 표의 저·중·고 결과는 **대기 / 발화 후보 / 발화 후보**입니다. ‘사용자 발화 중’을 켜면 중·고의 점수 기준은 계속 통과하고 최종 결과는 ‘보류’로 바뀝니다. 숫자 입력란에서 `0.69`, `0.70`, `0.71`을 비교할 수 있습니다.

**내 카메라로 확인하기.** GPU PC에서 기존 Qwen 환경으로 서버를 `--policy score_v3`로 시작하고, GUI를 여는 PowerShell에 `MINDMATE_VLM_SERVER_URL`과 같은 `MINDMATE_VLM_SERVER_TOKEN`을 설정합니다. ‘실제 카메라 관측’에서 카메라를 시작하고 1회 관측을 누릅니다. 약 10초 분량을 모으면 T−10초, T−5초, T의 세 프레임으로 한 번 추론합니다. 마지막 판정 시각과 각 프레임의 촬영 시각으로 현재 미리보기와 비교할 수 있습니다. [GPU·카메라 설정 및 실제 발화 시험](proactive_v3/README.md)

## 기술 스택과 폴더

Python, WebSocket Realtime API, NumPy/OpenCV/sounddevice, PyTorch/Transformers/bitsandbytes, SQLite, Tkinter를 사용합니다. 실제 검증 환경은 Windows 11/Python 3.12/CUDA GPU이며 다른 OS의 장치 실행은 보장하지 않습니다.

```text
mindmate/
├─ main.py, realtime_client.py, session_config.py
├─ config.py, .env.example, requirements*.txt
├─ handlers/                 # 서버 이벤트와 tool 호출
├─ db/                       # 외부 Memory HTTP 클라이언트
├─ proactive_v1/             # V1·공용 Agent·장치·GUI·VLM·tests (V2 이전 경로 호환 wrapper 포함)
│  └─ runtime/               # 로컬 DB·모델·로그·감사 결과(V2 실행 기록 포함), Git 제외
├─ proactive_v2/             # V2 기기 실행·GPU 서버·PIR·DB 정리·발화 정책·설정·tests
├─ proactive/app/hardware.py # 공유 카메라·마이크 어댑터만 유지
├─ experiments/activity_recognition/
│  ├─ vlm_ab/                # V2가 재사용하는 필수 backend/유틸리티
├─ tests/                    # 콘솔·연동·기존 proactive 테스트
├─ tools/publication_audit.py
└─ docs/                     # 공개 가이드와 상태 설명
```

`experiments/` 일부는 운영 import에 필요하므로 통째로 지우면 안 됩니다. 가상환경·모델·실제 DB·시험 원본은 로컬에 보존하며 Git에는 포함하지 않습니다. 개인 기록이 담긴 기존 연구 보고서는 공개 요약과 분리했습니다.

## 설치 및 실행

환경별 설치, 모델 준비, 선택적 Calendar 설정은 [설치 가이드](docs/setup.md)에 있습니다. 아래는 **앱·GPU 환경과 인증이 이미 준비된 경우**의 실행 명령입니다. 저장소를 받는 것만으로 모델이나 외부 Memory 서버가 준비되지는 않습니다.

`.env.example`을 `.env`로 복사하고 본인의 인증·Memory 주소를 설정하세요. 기존 `.env`는 덮어쓰지 마세요. 예제는 대화 자동 저장을 꺼 둡니다. 필요할 때 해당 설정을 직접 선택할 수 있습니다.

```powershell
# 저장소 루트에서 각각 실행
.\venv\Scripts\python.exe main.py
.\venv\Scripts\python.exe main.py --proactive-v1
.\venv\Scripts\python.exe main.py --proactive-v2
.\venv\Scripts\python.exe main.py --visual-intent
```

카메라를 사용하는 시험을 동시에 실행하지 마세요. 원격 기억에 저장하지 않는 명시적 테스트 Task도 지원합니다.

```powershell
.\venv\Scripts\python.exe main.py --visual-intent --visual-intent-test-task "통합 검증용 알림"
```

`--proactive-v1`, `--proactive-v2`(=`--visual-intent`), 기존 `--proactive`는 서로 동시에 지정할 수 없습니다. 기본 설정에서 장치 서비스는 비활성입니다. `--no-proactive`는 설정과 관계없이 비활성화합니다. 종료는 콘솔의 `q`이며 실장치에서는 `live_closed`와 worker 종료를 확인합니다.

V2 Visual Intent 실행 중 `you >`에서 다음 명령을 사용할 수 있습니다.

```text
/proactive settings
/proactive level low
/proactive level medium
/proactive level high
/proactive pause
/proactive on
```

현재 기본 V1/V2 Task 정책은 모든 강도에서 같고 최소 개입 간격은 5분입니다. `pause`는 개입만 끄고 장치는 유지하며, `on`으로 재개합니다. `off`는 개입 끄기를 저장하고 장치까지 종료합니다. 다음 실행에서도 설정을 유지하므로 필요하면 `on`을 입력하세요. `/proactive tasks`로 Task ID를 확인하고 개별 중요도·알림 시각을 설정할 수 있습니다. [공통 알림 설정](docs/task-reminders.md)을 참고하세요.

## 테스트와 공개 준비

테스트는 API·카메라·GPU를 Mock하는 회귀와 실제 장치 검증을 구분합니다. [테스트 가이드](docs/testing.md)에 환경별 명령과 기존 실패가 있습니다. 자동 테스트 성공을 실제 사용자 검증으로 해석하지 않습니다.

```powershell
.\venv\Scripts\python.exe tools/publication_audit.py --history
```

감사 도구는 Git 후보, 파일별 분류·용량, 중복·검토 후보, 제한된 비밀값 검사를 수행합니다. 결과는 Git 제외 `proactive_v1/runtime/publication-audit/`에만 기록하며 원본 데이터·Git index·이력을 변경하지 않습니다. 정규식 검사는 민감 정보 부재를 보증하지 않습니다.

- [문서 목록](docs/README.md)
- [구현별 책임과 외부 서비스](docs/architecture.md)
- [제3자 구성요소와 라이선스](THIRD_PARTY_NOTICES.md)

프로젝트 자체의 배포 라이선스는 아직 지정하지 않았습니다. 제3자 라이선스가 프로젝트 전체에 적용되는 것으로 해석하면 안 됩니다. 공개 전 소유자가 코드의 배포 권한 및 라이선스를 확인해야 합니다.
