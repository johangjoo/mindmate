# mindmate

Mindmate는 `wakeword -> OpenAI Realtime API` 흐름을 PC와 Raspberry Pi에서 테스트하기 위한 프로젝트입니다.

## 프로필 구조

- `pc`: `settings/assistant_profile.pc.json`
  - `openWakeWord` 기반 custom ONNX wakeword 사용
- `pi`: `settings/assistant_profile.pi.json`
  - `Porcupine` 기반 custom `.ppn` / `.pv` 사용
- 기본값
  - `MINDMATE_PROFILE`를 지정하지 않으면 `pc` 프로필을 사용

## 주요 파일

- `src/main.py`
  - 메인 실행 경로
- `src/config.py`
  - `.env` 와 프로필 로드
- `src/wakeword/factory.py`
  - 프로필에 따라 wakeword 엔진 선택
- `src/wakeword/porcupine_detector.py`
  - Porcupine 감지기
- `src/wakeword/openwakeword_detector.py`
  - openWakeWord 감지기
- `scripts/test_wakeword.py`
  - wakeword 단독 테스트
- `scripts/check_pi_ready.py`
  - Pi 실행 전 환경/모델 파일 점검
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

`pi` 프로필 또는 `Porcupine` 엔진을 쓰는 경우 추가:

```env
PICOVOICE_ACCESS_KEY=...
```

선택:

```env
MINDMATE_PROFILE=pc
OPENAI_TEXT_MODEL=gpt-5
OPENAI_TTS_MODEL=gpt-4o-mini-tts
OPENAI_TTS_VOICE=alloy
```

## 설치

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

`models/porcupine/*.ppn`, `models/porcupine/*.pv` 파일은 저장소에 포함되지 않으므로 Pi에도 직접 복사해 두어야 합니다.

### PC

```powershell
cd C:\Mindmate
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-pc.txt
$env:MINDMATE_PROFILE="pc"
```

## 오디오 장치 확인

라즈베리파이에서 마이크나 스피커 장치 이름을 확인하려면:

```bash
python ./scripts/list_audio_devices.py
```

필요하면 그 이름을 프로필의 `input_device`, `output_device`에 넣으면 됩니다.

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

- Pi는 `requirements.txt`만 설치해도 실행 가능하도록 구성했습니다.
- PC의 `openWakeWord` 실험은 `requirements-pc.txt`를 사용하면 됩니다.
