# mindmate

로컬 PC와 Raspberry Pi에서 `웨이크워드 대기 -> 호출어 감지 -> OpenAI Realtime 대화 -> 다시 대기` 흐름을 검증하기 위한 Mindmate 프로토타입입니다.

## 현재 구조

- 웨이크워드는 `openWakeWord` 기반입니다.
- 한국어 호출어는 `openWakeWord` 기본 모델이 아니라 커스텀 모델 파일이 필요합니다.
- 대화 중 음성 입출력은 OpenAI Realtime API로 처리합니다.
- 라즈베리파이에서는 `PipeWire/PulseAudio echo-cancel` 가상 장치를 기본 입력/출력으로 두고 쓰는 구성을 권장합니다.

## 설정 파일

- `.env`
  - OpenAI API 키
- `settings/assistant_profile.json`
  - 캐릭터 설정
  - 오디오 설정
  - 웨이크워드 표시 문구
  - `openWakeWord` 모델 경로와 감도 설정

## 실행 전 준비

1. 가상환경 활성화

```powershell
cd C:\Mindmate
.\.venv\Scripts\Activate.ps1
```

2. 의존성 설치

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

라즈베리파이에서는 `openWakeWord`의 Linux 의존성(`tflite-runtime`) 때문에 일반 `requirements.txt` 설치가 실패할 수 있습니다. 이 프로젝트는 `onnx` 경로만 쓰므로 라즈베리파이에서는 아래 스크립트를 사용합니다.

```bash
bash ./scripts/install_openwakeword_rpi.sh
```

3. `openWakeWord` 커스텀 모델 준비

`settings/assistant_profile.json`의 `wake_model_paths`에 들어 있는 경로에 커스텀 `.onnx` 또는 `.tflite` 모델 파일을 두어야 합니다.

예시:

```json
"wake_model_paths": [
  "models/openwakeword/mindmate.onnx"
]
```

## 실행

```powershell
python .\src\main.py
```

실행 흐름:

1. 대기 모드에서 호출어를 기다립니다.
2. 예: `민드야`
3. 호출어가 감지되면 Realtime 대화 모드로 들어갑니다.
4. 일정 시간 입력이 없으면 다시 대기 모드로 돌아갑니다.

## 주요 설정 항목

`settings/assistant_profile.json`에서 직접 수정할 수 있습니다.

- `wake_phrases`
- `wake_aliases`
- `wake_model_paths`
- `wake_threshold`
- `wake_patience`
- `wake_debounce_seconds`
- `wake_vad_threshold`
- `wake_inference_framework`
- `wake_sample_rate`
- `awake_idle_seconds`
- `voice`
- `instructions`

## 웨이크워드 디버그

아래 스크립트로 현재 모델 점수를 볼 수 있습니다.

```powershell
python .\scripts\test_wakeword.py
```

디버그 출력 예시:

- `[score] mindmate=0.213`
- `[감지 성공] mindmate`

## 참고 문서

- [openWakeWord](https://github.com/dscripka/openWakeWord)
- [Realtime API reference](https://developers.openai.com/api/reference/resources/realtime)
