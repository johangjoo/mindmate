# CosyVoice·Qwen TTS 서버

MindMate의 응답 텍스트를 개인 음성으로 합성하는 PC GPU 서버입니다. 기존 실행 경로와 호환되도록 `cosyvoice3/` 폴더 안에 두 엔진을 둡니다. 녹음 준비·CosyVoice 학습·비교 실험은 별도 [mindmate-lab](https://github.com/johangjoo/mindmate-lab/blob/6f8afe3a17d5512063b9785439e718cd2b3d5935/README.md)에서 관리합니다.

## 엔진과 출력

| 요청의 `tts_model` | 모델 | 개인 음성 입력 |
|---|---|---|
| `cosyvoice` | Fun-CosyVoice3-0.5B-2512 | 기본 또는 별도 학습 모델 + 기존 화자 프로필 |
| `qwen-0.6b` | Qwen3-TTS-12Hz-0.6B-Base | 기존 참조 또는 계정에 등록한 참조 음성·전사 |
| `qwen-1.7b` | Qwen3-TTS-12Hz-1.7B-Base | 기존 참조 또는 계정에 등록한 참조 음성·전사 |

출력은 mono 24 kHz PCM16입니다. Qwen은 이 경로에서 가중치를 재학습하지 않습니다. 새 녹음 등록과 전사 확인은 PC의 인증된 음성 API에서 처리하며 모델 학습과 구분합니다. Live의 설명 기반 음성 생성은 별도 외부 API 기능이며 이 GPU 서버에서 만들지 않습니다.

## 실행 구조

클라이언트는 사용자 키로 PC API의 `/users/{user_id}/inference/tts`에 연결하고 그 아래 `/v1/tts`로 합성을 요청합니다. 내부 합성 포트를 인터넷에 직접 노출하는 구성이 아닙니다.

| 서비스 | 기준 주소 | 역할 |
|---|---|---|
| PC 인증 API | loopback 8000 및 별도로 설정한 공개 HTTPS | 인증·모델·등록 음성 소유권 확인 |
| CosyVoice | `127.0.0.1:18766` | 서비스 운영용 합성 |
| Qwen | `127.0.0.1:18786` | 요청한 Base 모델 합성 |
| CosyVoice 개발 실행 | `127.0.0.1:8765` | PowerShell 스크립트 기본값 |

설정은 [루트 .env.example](../../.env.example)을 따릅니다. Qwen 내부 중계는 현재 18786을 사용하므로 백엔드 포트만 바꾸면 연결되지 않습니다. Pi는 GPU 모델을 설치하지 않고 PC 서버를 이용합니다.

## CosyVoice 설치

Windows + WSL2 Ubuntu 22.04, NVIDIA GPU를 기준으로 합니다. 설치 스크립트는 고정된 CosyVoice 소스와 모델을 내려받고 PyTorch 2.8.0 / CUDA 12.8 환경을 구성합니다. 모델·GPU 환경의 기본 위치는 WSL 사용자 데이터 폴더이며 `MINDMATE_COSYVOICE_RUNTIME`으로 바꿀 수 있습니다.

저장소 루트 PowerShell에서 명시적으로 실행합니다.

```powershell
.\tts_experiments\cosyvoice3\scripts\setup.ps1
```

이 스크립트는 **CosyVoice만** 설치합니다. Qwen 환경·가중치와 서비스 구성은 별도입니다.

1. [화자 설정 예제](speaker_profiles/voices.example.json)를 같은 폴더의 `voices.json`으로 복사합니다. 기존 설정은 보존합니다.
2. 사용 허가가 있는 참조 WAV와 내용에 맞는 UTF-8 전사를 준비합니다.
3. `prompt_audio`, `prompt_text_file`에 경로를 지정합니다. 상대 경로는 `voices.json` 위치 기준입니다.
4. 참조 음성·전사·개인 설정은 Git에 포함하지 않습니다.

`study`·`cooking` 같은 설정 이름은 기존 음성 프로필 식별자이며 현재 기억을 캐릭터별로 나눠 저장한다는 뜻은 아닙니다.

별도 학습 모델은 `MINDMATE_COSYVOICE_MODEL_DIR`에 준비된 모델의 WSL/Linux 절대 경로를 설정합니다. `cosyvoice3.yaml`과 `llm.pt`가 있어야 합니다. 스크립트는 명시 인수→프로세스 환경→루트 `.env` 순서로 경로를 읽으며 값이 없으면 기본 모델을 사용합니다. 학습 모델에서도 화자 프로필의 참조 음성을 계속 적용합니다.

개발용 단독 실행:

```powershell
.\tts_experiments\cosyvoice3\scripts\server.ps1 -Port 8765
```

별도 터미널의 상태 조회:

```powershell
Invoke-RestMethod http://127.0.0.1:8765/health
```

`model_source=fine_tuned`는 학습 모델을 로드했다는 표시입니다. 발음·음질이나 클라이언트 스피커 재생 성공을 뜻하지 않습니다.

## Qwen 준비

별도 WSL Python 환경이 필요합니다. 현재 코드는 `cuda:0`, bfloat16, SDPA를 사용하며 CPU 대체 경로는 없습니다. 일반 엔진에는 `torch`, `qwen_tts`, `huggingface_hub`, `numpy`가 필요합니다. 기존 PC에서 확인한 조합은 PyTorch 2.8.0+cu128, Transformers 4.57.3, qwen-tts 0.1.1입니다.

서버 실행 전에 **실행 계정의 Hugging Face 캐시**에 다음 모델을 준비합니다.

- `Qwen/Qwen3-TTS-12Hz-0.6B-Base`
- `Qwen/Qwen3-TTS-12Hz-1.7B-Base`

서버는 `local_files_only=True`로 가중치를 읽고 서비스 예시는 `HF_HUB_OFFLINE=1`을 사용합니다. 실행 중 모델 다운로드를 대신하지 않습니다. 새 환경은 모델 준비·GPU 의존성 설치를 먼저 마쳐야 합니다.

Qwen도 `speaker_profiles/voices.json`의 참조를 사용합니다. 등록 음성은 Windows API와 WSL이 같은 비공개 저장소를 읽을 수 있어야 합니다. [음성 저장 코드](../../server/voice_profiles.py)와 [참조 검증 코드](reference_voice.py)가 경로·revision을 확인합니다.

| 엔진 | 설정 | 동작 |
|---|---|---|
| 기본 | `MINDMATE_QWEN_ENGINE=standard` | 전체 합성 후 PCM 반환 |
| CUDA graph | `MINDMATE_QWEN_ENGINE=cuda-graph` | 합성 중 PCM 청크 전송 |

CUDA graph 경로에는 `faster_qwen3_tts`가 추가로 필요합니다. 서비스 예시는 0.3.2를 별도 설치 경로에 두고 `PYTHONPATH`로 선택합니다. [Qwen 서비스](../../tools/services/mindmate-qwen-tts.service.example)와 [스트리밍 설정](../../tools/services/mindmate-qwen-stream.conf.example)의 실행 사용자·저장소·Python·패키지 경로를 설치 위치에 맞춰 구성합니다. 서비스 예시 파일이 있는 것만으로 설치·시작되지 않습니다.

모델은 첫 합성 요청에서 로드합니다. 크기 변경이나 5분 유휴 후 가중치를 해제하므로 다음 요청에 준비 시간이 추가됩니다. 두 크기를 동시에 적재하지 않습니다. `/health`가 응답해도 모델 캐시·GPU 합성까지 확인된 것은 아닙니다.

## PC 서비스와 클라이언트

[CosyVoice 서비스 예시](../../tools/services/mindmate-tts.service.example)와 Qwen 서비스 예시는 설치 위치에 맞춰 준비한 뒤 사용합니다. 서버·DB·서비스 설정을 마친 Windows PC는 루트 `start_pc_server.cmd`와 `stop_pc_server.cmd`로 시작·종료합니다. 실행기는 WSL과 준비된 서비스를 관리하며 모델 환경을 새로 설치하지 않습니다.

모델·목소리 선택은 [노트북 안내](../../notebook/README.md), Pi의 계정 음성 선택·외부 TTS 엔진·장치 설정은 [Pi 안내](../../raspberry_pi/README.md)를 따릅니다. Pi는 계정의 기본 음성 선택을 사용하거나 외부 TTS를 사용할 때 Qwen 1.7B를 유지합니다. 내부 이름 `cosyvoice_tts`는 Qwen을 포함한 외부 TTS 경로를 뜻할 수 있으므로 실제 모델은 `tts_model`과 응답 헤더를 확인합니다.

Realtime 외부 TTS는 완성된 응답 텍스트를 받아 합성합니다. 최신 노트북의 Live 외부 TTS는 전사 조각을 정렬하고 문장 단위로 합성하며 Live 자체 PCM을 재생하지 않습니다. 합성과 재생 대기 시간이 추가됩니다. STOP은 클라이언트 재생을 중단하지만 공급자 계산까지 즉시 취소됐다는 뜻은 아닙니다.

클라이언트는 `prepare_spoken_tts_text()`로 숫자·기호를 발음용으로 정리합니다. 예를 들어 `2026년`을 `이천이십육년`으로 바꿉니다. 내부 TTS API를 직접 호출하면 이 전처리를 거치지 않습니다.

## 연구와 검증 범위

10 epoch CosyVoice 개인 모델과 기존 참조를 결합한 PC 합성·Pi 연동 기록이 있습니다. 개인 음질 우월성이나 정서 효과를 검증한 결과로 해석하지 않습니다.

[학습·비교 방법](https://github.com/johangjoo/mindmate-lab/blob/6f8afe3a17d5512063b9785439e718cd2b3d5935/tts_experiments/cosyvoice3/README.md)은 같은 참조·문장으로 기본 모델과 학습 모델의 지연·RTF·CER·화자 유사도를 비교합니다. [공개 초기 결과](https://github.com/johangjoo/mindmate-lab/blob/6f8afe3a17d5512063b9785439e718cd2b3d5935/tts_experiments/cosyvoice3/RESULTS.md)의 2.8~4.3초는 2026-08-02 공식 예제의 중국어 참조를 사용한 첫 청크 시간입니다. 현재 개인 모델·Qwen·전체 대화 지연과 직접 비교하지 않습니다.

Qwen 기본 엔진과 CUDA graph·스트리밍 전환 비교에서는 모델 준비·첫 PCM·전체 수신 시간을 구분했습니다. 기본 엔진의 전체 시간과 스트리밍의 첫 PCM을 같은 측정값으로 취급하지 않습니다. 음질·청크 경계·장치 에코·실제 스피커 지연은 별도 확인 대상입니다.

이 폴더와 별도 lab은 자동 동기화되지 않습니다. lab 링크는 확인한 공개 커밋에 고정했으며 로컬 Qwen 비교 UI 추가분은 그 게시본에 포함되지 않습니다.
