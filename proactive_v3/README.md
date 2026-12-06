# Proactive V3

V3.5는 게임, TV 시청, 가벼운 휴대폰 사용 중에도 알림을 제안합니다. 저장소 루트에서 `python v3.5/run.py web`으로 실행할 수 있습니다. [V3.5 실행 방법과 프롬프트](../v3.5/README.md)

## Windows에서 웹 테스트 열기

```powershell
Set-Location 'D:\Mind\mindmate'; .\venv\Scripts\python.exe -m proactive_v3.web
```

이 PC의 브라우저에서 [선제개입 테스트](http://127.0.0.1:8766/)가 열립니다. **카메라 시작**을 누르고 브라우저의 카메라 사용을 허용하면 10초 구간의 세 장으로 첫 관측을 시작합니다. 화면에는 실시간 영상, 마지막 판정의 입력 프레임과 시각, 모델의 점수와 근거가 표시됩니다. 강도를 바꾸면 같은 관측을 다시 비교합니다. 모의 테스트는 카메라와 GPU 없이도 사용할 수 있습니다.

웹 버전은 기존 로컬 Qwen 환경을 사용하고 브라우저와 같은 PC에서만 접속을 받습니다. 기본 모델 환경이 다르면 `--python GPU_PYTHON_경로`를 지정하세요. 모델을 사용하는 기존 Tk 테스트를 닫고 실행합니다. 이 화면의 ‘가능’은 해당 장면에서의 발화 후보입니다. 실제 Task 조회, 마이크 입력, 음성 재생은 수행하지 않습니다. 카메라 중지나 탭 닫기로 촬영을 끝내고, 서버를 실행한 터미널에서 Ctrl+C를 누르면 GPU 워커도 종료됩니다.

## Windows에서 GUI 열기

```powershell
Set-Location 'D:\Mind\mindmate'; python -m proactive_v3.gui
```

기본 화면에서 점수 `0.72`와 `CASUAL`을 그대로 두면 저·중·고가 각각 **대기 / 발화 후보 / 발화 후보**입니다. ‘사용자 발화 중’을 켜면 중·고의 점수는 통과하고 최종 결과는 보류됩니다. 강도를 선택하면 해당 행이 강조됩니다. 키, 카메라, GPU 연결 없이 슬라이더와 숫자 입력, 집중 상태, 방해 금지, Task 유무를 바꿀 수 있습니다.

## 실제 카메라와 GPU

GPU PC와 GUI PC 모두 같은 버전의 저장소를 사용합니다. 아래 명령은 저장소 루트의 PowerShell 기준입니다.

1. GPU PC에서 기존 CUDA, Qwen3-VL-4B-Instruct NF4 환경과 로컬 가중치를 준비합니다. 기존 체크포인트 위치를 쓰면 `MINDMATE_VLM_MODEL_PATH` 설정은 생략합니다. 토큰 자리에는 두 PC에서만 공유할 공백 없는 임의 영문·숫자 문자열(최소 24자)을 입력합니다. [기존 GPU 환경 준비](../proactive_v2/DEVICE.md)

   ```powershell
   $env:MINDMATE_VLM_SERVER_TOKEN = 'REPLACE_WITH_SHARED_RANDOM_TOKEN'
   # 다른 위치에 가중치를 설치했을 때만 다음 경로를 실제 경로로 바꾸어 설정
   # $env:MINDMATE_VLM_MODEL_PATH = 'D:\models\Qwen3-VL-4B-Instruct'
   .\experiments\activity_recognition\.venv\Scripts\python.exe -m proactive_v2.visual_intent_server --policy score_v3 --port 8765
   ```

2. 같은 PC에서는 아래의 localhost 주소를 사용합니다. 별도 GPU PC에서는 서버 명령에 `--host 0.0.0.0`을 추가하고 GUI 주소를 실제 GPU PC 주소로 바꿉니다. HTTP 전송은 신뢰할 수 있는 LAN/VPN에서 사용합니다. GUI Python에는 OpenCV와 NumPy가 필요합니다. 현재 프로젝트의 기기 가상환경이 있으면 아래처럼 그 Python으로 GUI를 실행합니다. 새 환경에서는 `python -m pip install -r proactive_v1/requirements-laptop.txt`로 기존 기기 의존성을 설치할 수 있습니다.

   ```powershell
   $env:MINDMATE_VLM_SERVER_URL = 'http://127.0.0.1:8765'
   $env:MINDMATE_VLM_SERVER_TOKEN = 'REPLACE_WITH_SHARED_RANDOM_TOKEN'
   # 기본 카메라가 0이 아닌 경우에만 설정
   # $env:MINDMATE_CAMERA_INDEX = '1'
   .\venv\Scripts\python.exe -m proactive_v3.gui
   ```

3. Windows에서 데스크톱 앱의 카메라 접근을 허용합니다. GUI의 실제 카메라 탭에서 **카메라 시작 → 1회 관측** 또는 **연속 관측 시작**을 누릅니다. 카메라 영상 약 10초가 필요하며 GPU는 첫 요청에서 모델을 로드합니다. 첫 로드가 응답 제한 시간을 넘기면 로드 완료 후 다시 관측할 수 있습니다. 같은 장면의 강도 버튼은 저장된 점수만 다시 비교합니다.

GUI는 **관측 전용 · 음성 재생 없음**으로 동작합니다. 실제 일정, 마이크, 스피커, OpenAI 키는 이 시험에 필요하지 않습니다. 왼쪽의 라이브 영상과 모델에 전송한 JPEG 세 장을 각각 확인할 수 있습니다. 모델은 세 프레임에 대해 `score`, `attention`, 과거·현재 관측과 `reason`을 한 번에 반환합니다. 표의 ‘장면 판단’은 강도별 대기·보류·발화 후보를 보여주고 실제 기기 발화는 ‘평가 안 함’으로 표시합니다.

모의 탭으로 돌아가면 카메라가 닫히고 추가 관측이 멈춥니다. 마지막 판정은 유지되며, 다시 촬영하려면 실제 탭에서 ‘카메라 시작’을 누릅니다.

## 점수와 평가 기록

점수는 **현재 보이는 장면에서 짧은 일정 알림을 음성으로 전달하기에 얼마나 적절한가**에 대한 모델의 평가입니다. 집중해서 필기·타이핑하는 근거는 낮게, 가벼운 일상 활동은 중간 범위로, 편히 쉬는 근거는 높게 평가하도록 요청합니다. 얼굴만 보이거나 활동을 식별하기 어려우면 `UNKNOWN`으로 보류합니다.

| proactive_level | 강도 | 점수 통과 조건 |
|---|---|---|
| low | 저 | score ≥ 0.85 |
| medium | 중 (초기값) | score ≥ 0.70 |
| high | 고 | score ≥ 0.55 |

임계값은 실험용 초기값입니다. GUI와 기기는 같은 비교 함수를 사용합니다. 모델에 전달되는 프롬프트는 모든 강도에서 같습니다. 점수가 없거나 JSON 숫자 이외의 값, 비유한 수, 범위 밖 값이면 해당 관측을 보류합니다. [공통 점수 정책](../proactive_v2/score_policy.py)

연속 관측 중 **이 판정 고정해 평가**를 누르면 해당 장면의 프레임 세 장과 근거가 별도 창에 고정됩니다. **지금 말 걸어도 괜찮음** 또는 **지금은 기다렸으면 함**을 누르면 그 관측 ID에 평가가 붙습니다. 최근 기록의 ‘선택 장면 보기’로 이번 실행에서 본 장면을 다시 열 수 있습니다.

실제 판정은 자동 기록하고 모의 입력은 ‘모의 판정 기록’을 누를 때 기록합니다. 기록의 관측 시각은 마지막 입력 프레임의 촬영 시각입니다. 행을 선택하면 판정이 끝난 시각도 볼 수 있습니다. 모델이 점수를 잘못 반환한 관측은 점수 칸에 ‘—’가 표시되고 보류 사유가 남습니다. GUI는 최근 100개 기록과 평가를 `%LOCALAPPDATA%\MindMate\proactive_v3\history.sqlite3`에 보관합니다. 이미지와 음성은 이 DB에 기록하지 않습니다. V3의 카메라 프레임과 GPU 워커의 이미지 입력은 메모리에서 처리합니다.

## 실제 Task 발화 시험

카메라 GUI를 닫아 장치를 해제하고, v2에서 사용하는 Task 서버·사용자·Realtime 인증, 카메라·마이크·스피커, 사람 검출 모델을 준비합니다. GPU URL과 토큰은 위와 같습니다. 실행하면 전달 시각이 된 실제 Task에 음성을 재생하고 기존 사용자별 전달 이력에 기록합니다. [기기 설정과 인증 변수](../proactive_v2/DEVICE.md)

```powershell
.\venv\Scripts\python.exe -m proactive_v3.device_runtime --proactive-level medium
```

`--proactive-level low|medium|high`로 기기 강도를 설정합니다. 생략하면 기존 사용자 설정을 읽고, 새 사용자는 `medium`에서 시작합니다. 실제 기기는 기존 PIR·사람 수·발화·대화·DND·일시정지·관측 최신성·장면 변화·Task 유효성·중복·쿨다운 검사를 적용합니다. 예약한 음성도 재생 직전에 Task와 최신 상태를 다시 검사합니다. GUI의 강도 선택과 평가는 기기의 설정이나 Task 전달 이력을 수정하지 않습니다.

V2의 `focus_aware` 경로에서는 브리지가 `WAIT`를 차단하고 예측기에서도 `ASK_PERMISSION`만 허용합니다. V3에서는 두 지점 모두 같은 점수 판단을 사용합니다. 원래 모델 결정은 진단용으로 보존하고, 집중·활동 불명은 `attention`으로 명시적으로 차단합니다. v2 실행 명령과 5·6필드 형식은 계속 지원합니다.

## 검증 예시

실제 로컬 Qwen3-VL-4B / NF4와 HTTP 전송으로 기존 공개 예제 사진 두 장을 시험했습니다. 각 사진을 세 촬영 시점에 반복 입력했습니다. 타이핑 사진은 **0.20 / FOCUSED / WAIT**, 소파 휴식 사진은 **0.70 / CASUAL / WAIT**였습니다. 두 번째 사진은 중·고에서 점수 기준을 통과합니다. 이 예시는 정지 사진 재생 결과이며, 개인별 적합도는 카메라에서 본 장면과 본인의 평가를 함께 기록해 확인할 수 있습니다.

저장소 루트에서 다음 명령으로 장비 없는 회귀 테스트를 실행할 수 있습니다.

```powershell
.\venv\Scripts\python.exe -m pytest -q tests proactive_v1/tests proactive_v2/tests proactive_v3/tests
```
