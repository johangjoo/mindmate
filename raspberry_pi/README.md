# Raspberry Pi 로봇 설치

64비트 Raspberry Pi OS(aarch64), Python 3.11 이상, Git과 sudo 권한이 있는 일반 계정이 필요하다. 화면을 사용할 때는 데스크톱 세션에서 설치한다. 저장소 경로에는 공백과 %를 쓰지 않는다. 음성 통화와 웹 검색은 유료 API를 사용할 수 있다. 선제개입을 켜면 판단에 필요한 카메라 프레임을 서버로 전송한다. 사용자가 동의한 환경에서만 켠다.

## 1. 설치 파일 준비

PC의 HTTPS API, 계정과 API 키, TTS·VLM 추론 서버를 준비한다. 아래 명령은 저장소 루트 기준이다. JHJ 브랜치를 사용할 때는 복제 명령의 main을 JHJ로 바꾼다.

```bash
git clone --filter=blob:none --sparse --branch main https://github.com/johangjoo/mindmate.git mindmate
cd mindmate
git sparse-checkout set raspberry_pi
bash raspberry_pi/install.sh
```

`install.sh`는 [Pi 실행 폴더](sparse-checkout.txt)를 가져오고 오디오 패키지, `.venv-pi`, 호출어 모델을 설치한다. 최초 실행 때만 [.env 예시](.env.pi.example)를 루트 `.env`로 복사한다. `.env`와 `settings/assistant_profile.pi.local.json`은 장치에만 보관한다. 새 설치에서는 로컬 프롬프트 로그 생성을 끈다. 기존 설치의 로그 저장을 끄려면 `MINDMATE_PROMPT_LOG_DIR=off`로 변경한다. Git에 올리거나 터미널 출력을 공유하지 않는다.

## 2. 호출어 모델

새 장치는 [한국어 Zipformer 174M 고정 버전](https://huggingface.co/kangkyu/icefall-asr-ko-streaming-zipformer-174m/tree/43f2ae25ceec9110d80b58d38419f02d618305b2)의 INT8 chunk-16을 사용한다. [다운로더](../tools/download_korean_model.py)가 `tokens.txt` 및 `-epoch-99-avg-1-chunk-16-left-128.int8.onnx`로 끝나는 encoder, decoder, joiner 파일을 임시 폴더에 내려받는다. 네 파일의 SHA-256이 모두 맞으면 `models/icefall-asr-ko-streaming-zipformer-174m/`에 설치한다. 가중치는 Git에 포함되지 않는다.

```bash
.venv-pi/bin/python tools/download_korean_model.py --model 174m --verify-only
```

검증에 실패하면 기존 폴더를 별도로 백업해 옮긴 뒤 `--verify-only`를 빼고 다시 실행한다. 수동 설치 시 위 네 파일을 같은 폴더에 원래 이름으로 둔다. 정상적인 기존 로컬 프로필은 업데이트해도 유지된다. 구형 2024 모델에서 전환하려면 174M을 설치·검증한 뒤 로컬 프로필의 `wake_engine`을 `sherpa`, `wake_model_path`를 `models/icefall-asr-ko-streaming-zipformer-174m`으로 바꾸고 서비스를 재시작한다. `--model 2024`는 구형 모델용이다.

## 3. 카메라와 센서

카메라 인식 환경은 별도 설치한다. CSI 카메라 사용 시 시스템 Picamera2와 ARM64용 MediaPipe 환경을 분리할 수 있다. 아래 예시는 Python 3.12가 설치된 경우다. 3.11도 사용할 수 있다.

```bash
sudo apt-get install -y python3-picamera2
python3.12 -m venv .venv-gesture
.venv-gesture/bin/python -m pip install -r gesture/requirements.txt
mkdir -p gesture/models
curl -fL 'https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task' -o gesture/models/hand_landmarker.task
realpath --no-symlinks .venv-gesture/bin/python
```

`.env`의 `MINDMATE_GESTURE_PYTHON`에 마지막 명령이 출력한 가상환경 Python 절대경로를 넣는다. `MINDMATE_GESTURE_CAMERA=picamera2`, `MINDMATE_GESTURE_CAMERA_PYTHON=/usr/bin/python3`을 지정한다. [제스처 설치 설명](../gesture/README.md)을 함께 확인한다.

선제개입에는 인원 판정 모델도 필요하다. [YSI 원본 명세](https://github.com/johangjoo/mindmate/blob/6454347d84674feaa2f226652a961eee27f11bb3/v3.5/proactive_v1/model_manifest.json)의 파일 출처, 크기와 SHA-256을 확인해 `mobilenet.prototxt`, `mobilenet.caffemodel`, `MobileNet-SSD-LICENSE`를 `gesture/models/`에 둔다. `.venv-gesture/bin/python -c "from gesture.scene_presence import PersonCounter; PersonCounter()"`로 로딩을 점검한다. PIR 번호는 BCM 기준이며 `MINDMATE_PIR_PIN` 기본값은 27이다.

카메라와 PIR을 쓰지 않을 때는 `.env`에서 `MINDMATE_GESTURE_ENABLED`, `MINDMATE_PIR_ENABLED`, `MINDMATE_PROACTIVE_ENABLED`, `MINDMATE_PROACTIVE_SPEAK` 네 항목을 모두 `false`로 둔다.

## 4. 계정 및 자동 실행

```bash
bash raspberry_pi/list_audio_devices.sh
bash raspberry_pi/setup.sh --kiosk
```

`setup.sh`는 설치를 다시 확인하고 `OPENAI_API_KEY`, `MINDMATE_SERVER_URL`(HTTPS), `MINDMATE_USER_ID`, `MINDMATE_API_KEY` 중 비어 있는 값을 묻는다. 서버 인증과 TTS 상태 점검에 성공하면 서비스를 등록·재시작한다. 음성 출력은 Qwen3-TTS 1.7B, 기본 추론 강도는 medium이다. 기존 설정의 추론 강도는 보존한다. YSI V3.5가 기본이며 장면 판정 방식을 바꾸려면 `MINDMATE_PI_SCENE_VARIANT`에 `v3_5` 또는 `j`를 지정한다.

- 로봇 화면은 `mindmate-voice.service` 사용자 서비스와 Chromium 자동 시작을 사용한다. [화면·진단](kiosk/README.md)
- 화면 없는 설치는 `bash raspberry_pi/setup.sh --headless`로 실행한다. 시스템 서비스 `mindmate-pi.service`가 사용된다. 두 음성 서비스를 동시에 실행하지 않는다.
- 마이크·스피커 설정은 로컬 프로필의 `input_device`, `output_device`를 조정한다. `bash raspberry_pi/check.sh`는 로컬 모델과 오디오를, `bash raspberry_pi/check.sh --network`는 서버 인증과 TTS도 확인한다.
- 수동으로 `bash raspberry_pi/run.sh`를 실행하기 전 자동 서비스를 중지한다. 중복 실행하면 마이크와 화면 포트가 충돌한다.

## 업데이트

대화가 끝난 뒤 `bash raspberry_pi/update.sh --kiosk` 또는 `bash raspberry_pi/update.sh --headless`를 실행한다. 추적 파일의 변경이 없어야 한다. 현재 브랜치가 `main`이면 `origin/main`, `JHJ`이면 `origin/JHJ`만 가져와 fast-forward하고 설치 절차를 다시 실행한다. 다른 브랜치, 분리된 HEAD, 로컬 커밋으로 분기한 경우 진행하지 않는다. 기존 계정과 로컬 프로필은 유지하며 선택한 실행 방식에 맞춰 화면과 음성 출력 설정을 갱신한다.
