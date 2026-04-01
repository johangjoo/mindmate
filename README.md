# mindmate

Mindmate는 `wakeword -> OpenAI Realtime API` 흐름을 PC와 Raspberry Pi에서 테스트하기 위한 프로젝트입니다.

## 프로필 구조

- `pc`: `settings/assistant_profile.pc.json`
- `pi`: `settings/assistant_profile.pi.json`
- 기본값: `MINDMATE_PROFILE`를 지정하지 않으면 `pc`

현재 두 프로필은 모두 `openWakeWord` 기반 custom ONNX wakeword를 사용합니다.
PC와 Pi의 차이는 주로 하드웨어 의존 항목만 남겨두는 방향입니다.

- `input_device`
- `output_device`
- 필요하면 `chunk_ms`, `awake_idle_seconds`

## 주요 파일

- `src/main.py`
  - 메인 실행 경로
- `src/config.py`
  - `.env` 와 프로필 로드
- `src/wakeword/factory.py`
  - 프로필에 따라 wakeword 엔진 선택
- `src/wakeword/openwakeword_detector.py`
  - openWakeWord 감지기
- `scripts/test_wakeword.py`
  - wakeword 단독 테스트
- `scripts/check_pi_ready.py`
  - Pi 실행 전 의존성, 모델 파일, 리소스 파일, 오디오 장치 점검
- `scripts/list_audio_devices.py`
  - 입력/출력 장치 목록 확인
- `scripts/benchmark_whispercpp_gpt_tts.py`
  - `whisper.cpp -> GPT -> TTS` 지연시간 비교

## 환경 변수

필수:

```env
OPENAI_API_KEY=...
OPENAI_REALTIME_MODEL=gpt-realtime-mini
```

선택:

```env
MINDMATE_PROFILE=pc
OPENAI_TEXT_MODEL=gpt-5
OPENAI_TTS_MODEL=gpt-4o-mini-tts
OPENAI_TTS_VOICE=alloy
```

`PICOVOICE_ACCESS_KEY`는 현재 기본 실행 경로에서는 필요하지 않습니다.
나중에 `Porcupine`으로 되돌릴 때만 필요합니다.

## 설치

PC와 Raspberry Pi 모두 공통으로:

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### Raspberry Pi

1. 시스템 패키지

```bash
sudo apt update
sudo apt install -y python3-venv portaudio19-dev
```

2. 가상환경

```bash
cd ~/Mindmate
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

3. `.env` 설정

```bash
cp .env.example .env
```

4. 프로필 지정

```bash
export MINDMATE_PROFILE=pi
```

5. 실행 전 점검

```bash
python ./scripts/check_pi_ready.py
```

Pi에서는 아래 파일들이 실제로 있어야 합니다.

- `models/wakewords/mindmate_hybrid_v1.onnx`
- `models/wakewords/openwakeword_resources/melspectrogram.onnx`
- `models/wakewords/openwakeword_resources/embedding_model.onnx`

### PC

```powershell
cd C:\Mindmate
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
$env:MINDMATE_PROFILE="pc"
```

## 오디오 장치 확인

PC나 Raspberry Pi에서 장치 이름을 확인하려면:

```bash
python ./scripts/list_audio_devices.py
```

필요하면 프로필의 `input_device`, `output_device`에 그 이름을 넣으면 됩니다.

## wakeword 테스트

PC:

```powershell
$env:MINDMATE_PROFILE="pc"
python .\scripts\test_wakeword.py
```

Raspberry Pi:

```bash
export MINDMATE_PROFILE=pi
python ./scripts/test_wakeword.py
```

## 메인 실행

PC:

```powershell
$env:MINDMATE_PROFILE="pc"
python .\src\main.py
```

Raspberry Pi:

```bash
export MINDMATE_PROFILE=pi
python ./src/main.py
```

## wakeword 학습 자동화

- 문서: `docs/wakeword_training_automation.md`
- 실행 스크립트: `scripts/run_wakeword_training.py`
- 요청 예시: `settings/wakeword_training_request.json`

## 참고

- 현재 기본 방향은 `openWakeWord` 통일입니다.
- `Porcupine` 관련 코드는 남겨두었지만 기본 프로필에서는 사용하지 않습니다.
