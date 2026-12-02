# CJS STOP 손동작 입력

`origin/CJS b084548` 기반 통합에 `d6928f1`의 손바닥 방향·경계 검사를 병합했다(T-072).
모델은 같은 MediaPipe HandLandmarker다. 사용자 정책은 엄지 제외, 네 손가락 간격 제한 없음,
손바닥 방향, 네 손끝 경계와 연속 유지 조건을 사용한다. 전체 CJS/YSI 브랜치를 병합하지 않았다.
2026-11-22 PC·노트북에 반영했으며 Pi 실기기 배포는 사용자 요청으로 보류했다.

위 날짜는 당시 적용 기록이다. 현재 게시 소스의 기본 유지 시간은 1.0초이며 Pi 설치 예시·설정 기본값은 0.6초다. 실제 값은 `MINDMATE_GESTURE_HOLD_SECONDS`를 따른다. Pi의 공유 카메라·VLM 연결과 최신 적용 범위는 [Pi 안내](../raspberry_pi/README.md), 노트북 Live 동작은 [노트북 안내](../notebook/README.md)를 확인한다.

## 동작

Pi 화면 왼쪽 위에 감지 상태를 표시한다. 파랑=카메라 정상/손 없음, 노랑=손 검출,
초록=손바닥 후보, 분홍=STOP 인식 표시(1초). 손등·방향 불확실은 후보에서 제외한다.
호출어 대기 중 `손동작 테스트` 버튼으로 API 없이 카메라를 켜고 끌 수 있다.
호출어가 감지되면 테스트 카메라를 해제한 뒤 같은 세션의 중단 워커가 카메라를 연다.
대화 중에는 테스트 버튼이 비활성화된다. 오래된 감지 상태와 카메라 오류는 별도 문구로 표시한다.

- 엄지 자세와 엄지 끝 경계는 판정에서 제외한다. 나머지 네 손가락을 펴면 후보이며, 붙이거나 벌린 간격은 제한하지 않는다. 주먹/접힌 손가락은 제외한다.
  네 손가락 MCP–PIP–TIP 각도 ≥145°, 손끝–손목 거리 > PIP–손목 거리의1.04배로 약간의 굽힘을 허용한다.
  검지·중지·약지·소지 끝의 x/y는 화면1% 경계 안쪽에 있어야 한다. 엄지 끝은 이 검사에서도 제외한다.
  손목·검지/소지 MCP의 외적을 Left/Right 분류 및 화면 비율로 보정한 방향 점수0.15 이상을 요구한다.
  실제 원본 영상의 좌우반전·왼손/오른손·손등/옆면 인식률은 실기기 검증 항목이다.
- MediaPipe의 정규화 좌표를 영상의 픽셀 좌표로 바꿔 가로세로 비율에 따른 각도 왜곡을 보정한다.
  손목–중지 MCP 길이가 영상 짧은 변의 4%보다 작으면 제외한다.
- 640×480, 최대 약10fps. StopGate 한 곳에서 설정한 유지 시간(기본1.0초, Pi0.6초) 후1회 발생하며0.4초 해제 후 재무장한다.
  프레임 간격이0.5초를 넘거나 손 조건이 깨지면 유지 시간을 다시 센다. CJS의 별도3초 타이머는 넣지 않았다.
- 음성 클라이언트와 같은 장치의 별도 프로세스가 카메라 하나를 소유한다. JSON STOP·감지 상태를 전달하고 공유 카메라 모드에서는 프레임도 로컬 IPC로 전달한다.
  STOP 판정에는 외부 서버가 필요하지 않는다. 공유 카메라를 쓰는 VLM 기능은 별도로 사진을 서버에 보낼 수 있다.
  부모는 최신 이벤트1개만 보관하며0.5초 이상 지난 신호를 버린다. 영상 파일 저장은 하지 않는다.
- 대화 중 손동작을 판정한다. Pi는 대기 중 자동 분석·미리보기에도 공유 카메라를 사용할 수 있다.
  대기/듣기 중의 STOP은 응답을 생성하지 않는다. Realtime은 재생·합성을 중단하고 같은 세션에서 듣기로 돌아가며, 노트북 Live STOP은 해당 대화를 종료한다.
- 아래 취소·오디오 자르기·저장 제외는 루트 Realtime 경로의 처리다. 중단 시 로컬 PCM과 합성 작업을 비우고 생성 중이면 Realtime `response.cancel`을 전송한다.
  이후 해당 응답의 늦은 음성/텍스트/done 이벤트를 무시한다. STOP은 VAD의 `interrupt_response` 설정과 독립적이다.
- 직접 음성은 출력 콜백에 전달한 재생 길이로 `conversation.item.truncate`를 보낸다.
  CosyVoice는 텍스트와 실제 발음의 시간 정렬이 없어 중단된 응답 메시지 전체를 현재 Realtime 대화에서 제외한다.
  두 경로 모두 중단된 assistant 응답 전체를 세션 저장 목록에서 제외한다. 들은 앞부분까지 제외하는 보수적 처리다.
  이미 저장된 DB 기록을 삭제하지 않는다.
- 루트 Realtime은 STOP 후 0.6초 동안 캡처된 마이크 입력과 그 이전에 쌓인 입력을 버린다.
  장치별 잔향·첫 음절 손실은 실기기 확인이 필요하며 이 대기 시간이 AEC를 대체하지 않는다.

## PC 준비 (Python 3.12)

PC 시험 앱은 `pc_test_app/Start.cmd` 실행 후 `STOP 카메라`에서 번호(기본0)를 선택하고 켠다.
실제 카메라는 기본OFF이고 대화 중에만 손 인식을 켠다. 대기 중에는 미리보기만 유지하며,
PIR/상황 판단은 기존 모의 선택이다. 모든 앱 창이 닫히면 카메라를 해제한다.
노트북 앱은 기존 `Start-Laptop.cmd`와 실제 카메라 선택을 사용하며 V1/V2/J 기능을 유지한다.

`process_rgb()`는 별도 감지 모델이 아니라 카메라 RGB 배열을 기존 MediaPipe에 바로 전달하는 함수다.
CJS의 JPEG `process()`도 압축 해제 후 이 함수를 공유한다. 로컬 STOP마다 JPEG로 압축/해제할 필요가 없다.

프로젝트 루트 PowerShell에서 선택 전용 환경을 만든다. 기존 음성 환경은 그대로 사용한다.

```powershell
py -3.12 -m venv outputs/gesture-venv
outputs/gesture-venv/Scripts/python.exe -m pip install -r gesture/requirements.txt
Invoke-WebRequest 'https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task' -OutFile 'gesture/models/hand_landmarker.task'
```

기존 `.env`에 아래 항목만 추가한다. Python 경로는 실제 설치 위치의 절대 경로를 사용한다.

```dotenv
MINDMATE_GESTURE_ENABLED=true
MINDMATE_GESTURE_CAMERA=opencv
MINDMATE_GESTURE_CAMERA_INDEX=0
MINDMATE_GESTURE_PYTHON=<프로젝트 절대 경로>/outputs/gesture-venv/Scripts/python.exe
```

`MINDMATE_GESTURE_MODEL`로 모델 경로를 바꿀 수 있다. 생략하면 `gesture/models/hand_landmarker.task`다.
`MINDMATE_GESTURE_PYTHON` 생략 시 음성 클라이언트와 같은 Python을 사용한다.
모델과 가상환경은 로컬 자산이며 Git에 넣지 않는다. 끄려면 `MINDMATE_GESTURE_ENABLED=false`로 바꾸고 재시작한다.

## Raspberry Pi 준비

64bit Raspberry Pi OS와 Python 3.11/3.12를 전제로 한다. OS의 `python3-picamera2`가 필요하며
해당 패키지를 볼 수 있는 `--system-site-packages` 가상환경에서 위 requirements를 설치한다.
예: `python3 -m venv --system-site-packages outputs/gesture-venv`.
`MINDMATE_GESTURE_CAMERA=picamera2`, `MINDMATE_GESTURE_PYTHON=/프로젝트절대경로/outputs/gesture-venv/bin/python`을 사용한다.
모델은 PC와 같은 파일을 준비한다. 배포 스크립트가 이 환경을 자동 설치하지는 않는다.

MediaPipe 0.10.21은 PyPI Linux ARM64 wheel이 없어 ARM64에서는 0.10.18을 선택한다.
패키지 게시 목록 확인과 실제 Pi 실행 검증은 다르다. 설치/카메라 권한/메모리·CPU/성능은 Pi에서 확인해야 한다.
다른 프로세스가 같은 CSI 카메라를 잡고 있으면 동시에 사용할 수 없다. 현재 Pi는 이 워커의 프레임을
미리보기·장면 판단에 공유한다. STOP 판정 자체는 로컬에서 수행하고, VLM 장면 분석을 실행할 때는 선택한 사진을 PC 인증 API로 전송한다.

### Trixie: 카메라 Python 3.13 / 인식 Python 3.12 분리

시스템 Picamera2/libcamera가 Python 3.13인 경우, 기존 음성 Python 3.12로 별도 인식 환경을 만든다.
`--system-site-packages`로 3.13 전용 바인딩을 3.12에 노출하지 않는다.

```bash
.venv-pi/bin/python -m venv outputs/gesture-py312
outputs/gesture-py312/bin/python -m pip install -r gesture/requirements.txt
```

Pi의 `.env`에서 아래 값을 추가한다(실제 프로젝트 절대경로 사용).

```dotenv
MINDMATE_GESTURE_ENABLED=true
MINDMATE_GESTURE_CAMERA=picamera2
MINDMATE_GESTURE_PYTHON=<프로젝트 절대 경로>/outputs/gesture-py312/bin/python
MINDMATE_GESTURE_CAMERA_PYTHON=/usr/bin/python3
```

카메라 보조 프로세스는 시스템 Picamera2로 640×480 RGB/10fps를 캡처하고 제한된 로컬 파이프로
인식 프로세스에 전달한다. 캡처 시각을 보존하고 0.5초 이상 오래된 프레임은 버린다.
이 카메라 보조 프로세스는 원본 파일 저장·네트워크 전송을 하지 않으며 종료 시 함께 정리한다. 상위 Pi 장면 분석 경로의 사진 전송은 별개다.
2026-11-10 Pi5/Trixie에서 MediaPipe 1.2.2 및 1.0.0은 모델 초기화 중 SIGKILL로 종료되어
사용하지 않았다. RAM 부족 로그는 없었고 정확한 라이브러리 내부 원인은 미확정이다.
이 문단의 실기기 관찰은 2026-11-10 기록이다. 현재 적용·검증 범위는 [HANDOFF](../HANDOFF.md)를 따른다.

## 검증과 한계

오프라인 검사: `.venv/Scripts/python.exe -m unittest discover -s tests -p 'test_gesture*.py' -v`.
각도/화면비, 순간 검출·재무장, 오래된 이벤트, 실제 자식 프로세스 이벤트/종료,
직접 음성/CosyVoice 중단, 늦은 이벤트, 마이크 재개, 다음 응답, 종료 인사 중 STOP을 모의 검사한다.
실제 모델·카메라·유료 API·스피커 지연 검사는 포함하지 않는다.

설치 후 카메라만 진단하려면 선택 Python으로 `-m gesture.worker --camera opencv` 또는
`--camera picamera2`를 실행한다. API/DB 없이 `ready`, 손동작 시 `stop`, 실패 시 `error` JSON을 출력한다.
Ctrl+C로 종료한다. 음성 클라이언트와 동시에 실행해 카메라를 중복 점유하지 않는다.

손의2D좌표와 Left/Right 분류로 손바닥 방향을 추정하며, 사용자의 의도와 우연히 편 손은 구별하지 못한다.
한 손만 추적하며 조명·거리·가림·각도에 영향을 받는다. 설정한 유지 시간은 전체 중단 지연 보장값이 아니다.
이미 오디오 장치에 전달된 짧은 버퍼는 소리가 더 날 수 있다. 카메라/모델 오류는 화면과 콘솔에 알리고 음성 대화는 계속한다.

설계 근거: [Realtime 취소·삭제·오디오 자르기 이벤트](https://developers.openai.com/api/reference/resources/realtime/client-events),
[Picamera2 RGB 배열 포맷](https://github.com/raspberrypi/picamera2/blob/main/picamera2/request.py),
[MediaPipe 0.10.18 배포 파일](https://pypi.org/project/mediapipe/0.10.18/#files),
[0.10.21 배포 파일](https://pypi.org/project/mediapipe/0.10.21/#files).
