# mindmate

라즈베리파이 또는 PC에서 `Porcupine 웨이크워드 -> OpenAI Realtime 대화` 흐름을 검증하기 위한 프로젝트입니다.

## 현재 구조

- 웨이크워드: `Porcupine`
- 대화 엔진: `OpenAI Realtime API`
- 테스트 프로필:
  - PC: 내장 `porcupine` 키워드
  - Raspberry Pi: custom `.ppn` / `.pv`
- 비교 실험:
  - `whisper.cpp -> GPT-5 -> TTS` 벤치마크 스크립트 포함

## 주요 파일

- [src/main.py](/C:/Mindmate/src/main.py)
  - 메인 실행 경로
- [src/config.py](/C:/Mindmate/src/config.py)
  - `.env` 와 프로필 설정 로드
- [src/wakeword/porcupine_detector.py](/C:/Mindmate/src/wakeword/porcupine_detector.py)
  - Porcupine 웨이크워드 감지기
- [scripts/test_wakeword.py](/C:/Mindmate/scripts/test_wakeword.py)
  - 웨이크워드 단독 테스트
- [scripts/benchmark_whispercpp_gpt_tts.py](/C:/Mindmate/scripts/benchmark_whispercpp_gpt_tts.py)
  - whisper.cpp / GPT / TTS 지연시간 비교
- [scripts/realtime_tooling_example.py](/C:/Mindmate/scripts/realtime_tooling_example.py)
  - Realtime tool-calling 구조 리뷰용 예제

## 프로필 전환

환경변수 `MINDMATE_PROFILE` 로 전환합니다.

- `pc`
  - [settings/assistant_profile.pc.json](/C:/Mindmate/settings/assistant_profile.pc.json)
- `pi`
  - [settings/assistant_profile.pi.json](/C:/Mindmate/settings/assistant_profile.pi.json)

지정하지 않으면 기본 [settings/assistant_profile.json](/C:/Mindmate/settings/assistant_profile.json) 을 읽습니다.

## 실행 전 준비

1. 가상환경 활성화

```powershell
cd C:\Mindmate
.\.venv\Scripts\Activate.ps1
```

2. `.env` 준비

필수 값:

```env
OPENAI_API_KEY=...
PICOVOICE_ACCESS_KEY=...
OPENAI_REALTIME_MODEL=gpt-realtime-mini
```

권장 값:

```env
MINDMATE_PROFILE=pc
OPENAI_TEXT_MODEL=gpt-5
OPENAI_TTS_MODEL=gpt-4o-mini-tts
OPENAI_TTS_VOICE=alloy
WHISPER_CPP_CLI=C:\Mindmate\tools\whisper.cpp\build\bin\Release\whisper-cli.exe
WHISPER_CPP_MODEL=C:\Mindmate\tools\whisper.cpp\ggml-small.bin
WHISPER_CPP_VAD_MODEL=C:\Mindmate\tools\whisper.cpp\ggml-silero-v6.2.0.bin
```

3. 의존성 설치

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## 웨이크워드 테스트

PC:

```powershell
$env:MINDMATE_PROFILE="pc"
python .\scripts\test_wakeword.py
```

라즈베리파이:

```bash
export MINDMATE_PROFILE=pi
python ./scripts/test_wakeword.py
```

## 메인 실행

```powershell
python .\src\main.py
```

## whisper.cpp 벤치마크

```powershell
python .\scripts\benchmark_whispercpp_gpt_tts.py
```

결과 파일은 아래에 저장됩니다.

- [outputs](/C:/Mindmate/outputs)
