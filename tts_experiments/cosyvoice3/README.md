# CosyVoice 서버 실행

MindMate의 외부 음성 출력에 필요한 경량 코드다. 녹음 준비·파인튜닝·비교 실험은 [mindmate-lab](https://github.com/johangjoo/mindmate-lab)으로 분리했다.
이 폴더 경로는 기존 시작 스크립트와 로컬 참조 음성 경로를 유지하기 위해 보존한다.

## 모델과 실행 환경

- 모델: FunAudioLLM/Fun-CosyVoice3-0.5B-2512.
- 공식 소스: https://github.com/FunAudioLLM/CosyVoice
- 소스 고정 커밋: 074ca6dc9e80a2f424f1f74b48bdd7d3fea531cc.
- WSL2 Ubuntu 22.04 / Linux, NVIDIA GPU. 현재 설치 스크립트는 PyTorch 2.8.0 / CUDA 12.8 환경을 구성한다.
- 모델·GPU 가상환경은 ~/.local/share/mindmate/cosyvoice3에 다운로드한다. MINDMATE_COSYVOICE_RUNTIME으로 경로를 바꿀 수 있다.
- Raspberry Pi에는 GPU 모델을 설치하지 않고 TTS 서버 주소로 연결한다.

## 최초 설치

```powershell
cd C:\Mindmate\tts_experiments\cosyvoice3
.\scripts\setup.ps1
```

별도 참조 음성을 쓰는 기본 서버 설정:

1. speaker_profiles/voices.example.json을 voices.json으로 복사한다. 기존 설정이 있으면 유지한다.
2. inputs/study_voice.wav, inputs/cooking_voice.wav에 사용 허가가 있는 참조 음성을 준비한다.
3. speaker_profiles/study_voice.txt, cooking_voice.txt에 각 녹음의 정확한 전사를 UTF-8로 작성한다.
4. .\scripts\server.ps1을 실행한다. 개인 녹음과 전사는 Git에 포함되지 않는다.

기본 경로를 바꾸려면 voices.json의 prompt_audio, prompt_text_file을 수정한다. 상대 경로는 voices.json 위치 기준이다.

파인튜닝 모델을 기본으로 쓰려면 루트 `.env`에 WSL 절대 경로를 지정한다. 모델 가중치는 로컬 자산이며 Git에 포함하지 않는다.

```dotenv
MINDMATE_COSYVOICE_MODEL_DIR=/home/YOUR_WSL_USER/.local/share/mindmate/cosyvoice3/finetuned_models/VOICE_NAME/CHECKPOINT_NAME
```

`scripts/server.ps1`은 이 값을 읽어 `COSYVOICE_MODEL_DIR`로 WSL 서버에 전달한다. 값이 없으면 기존 기본 모델을 사용한다. `/health`의 `model_source=fine_tuned`와 `model_dir`로 실제 로드 결과를 확인한다. 화자 프로필은 별도이므로 파인튜닝 모델에서도 `voices.json`의 few-shot 참조 음성을 계속 적용한다.

## 실행과 확인

```powershell
.\scripts\server.ps1
Invoke-RestMethod http://127.0.0.1:8765/health
```

모델과 텍스트 전처리 보조 파일을 처음 받을 때는 준비 시간이 길어질 수 있다.
GET /health의 status=ready 이후 POST /v1/tts를 사용한다.
전체 서버 시작은 저장소 루트 start_mindmate.cmd에서 MINDMATE_OUTPUT_MODE=cosyvoice_tts일 때 수행한다.
그 시작 스크립트는 로컬 기본 포트 8765를 확인한다. 원격/다른 포트의 TTS는 서버를 따로 실행하고 클라이언트 환경 변수를 설정한다.

## 코드

- tts_server.py: /health, /v1/tts HTTP 서버.
- cosyvoice_runtime.py: 모델 로딩, 화자 등록, 스트리밍 합성.
- download_model.py, scripts/setup*: 외부 소스 및 모델 설치.
- synthesize.py, scripts/smoke*: 단일 합성 확인.
- [REALTIME_INTEGRATION.md](REALTIME_INTEGRATION.md): 연동 흐름.

CosyVoice 모델의 스트리밍 지원과 MindMate 전체 응답 지연은 다르다. 현재 클라이언트는 완성된 응답 텍스트를 받은 뒤 TTS 요청을 시작한다.

MindMate 클라이언트는 한국어 숫자를 합성 전에 한글 발음으로 변환한다(`src/korean_numbers.py`).
예: `2026년 → 이천이십육년`. 기본 CosyVoice 전처리가 한국어의 숫자도 영어로 변환할 수 있기 때문이다.
이 처리는 `/v1/tts` 서버 자체가 아닌 클라이언트의 `prepare_spoken_tts_text()`에 적용되므로,
외부에서 API를 직접 호출할 때는 원하는 한국어 발음으로 숫자를 풀어 써야 한다.
