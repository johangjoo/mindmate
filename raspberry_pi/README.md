# MindMate Raspberry Pi Runtime

라즈베리파이에서 음성 클라이언트만 실행하기 위한 전용 폴더입니다.
서버는 PC/클라우드에서 계속 실행하고, 라즈베리파이는 아래 역할만 담당합니다.

- wakeword 감지
- 마이크 입력과 스피커 출력
- OpenAI Realtime 세션 실행
- 세션 종료 후 memory server에 raw session 저장 및 extract 요청

## 1. 폴더만 받는 방법

`JHJ` 브랜치에서 라즈베리파이 전용 폴더만 먼저 받습니다.

```bash
git clone --filter=blob:none --no-checkout -b JHJ <YOUR_REPO_URL> mindmate-pi
cd mindmate-pi
git sparse-checkout init --cone
git sparse-checkout set raspberry_pi
git checkout
```

그 다음 설치 스크립트를 실행하면 `src`, `settings`, 필요한 `tools`만 추가로 받습니다.

```bash
cd raspberry_pi
bash install.sh
```

## 2. 환경 변수 설정

설치 후 루트에 생성된 `.env`를 편집합니다.

```bash
nano ../.env
```

필수 값:

```bash
OPENAI_API_KEY=...
MINDMATE_SERVER_URL=http://<server-ip>:8000
MINDMATE_USER_ID=johangjoo
MINDMATE_API_KEY=...
MINDMATE_CHARACTER_ID=study
```

`MINDMATE_SERVER_URL`은 라즈베리파이에서 접근 가능한 서버 주소여야 합니다.
PC에서 서버를 켰다면 `127.0.0.1`이 아니라 PC의 LAN IP를 넣습니다.

## 3. 준비 상태 확인

```bash
bash check.sh
```

확인 항목:

- `.env` 로드 여부
- `settings/assistant_profile.pi.json` 로드 여부
- sherpa-onnx wakeword 모델 존재 여부
- 마이크/스피커 장치 조회 가능 여부

오디오 장치 번호를 확인하려면:

```bash
bash list_audio_devices.sh
```

필요하면 `settings/assistant_profile.pi.json`의 `input_device`, `output_device`를 장치 번호나 이름으로 수정합니다.

## 4. 실행

```bash
bash run.sh
```

기본 흐름:

1. wakeword `진석` 계열 감지
2. memory server에서 active character memory pack 조회
3. OpenAI Realtime 세션 시작
4. 대화 종료 시 raw session 저장 및 extract 요청

## 5. 업데이트

라즈베리파이에서 최신 `JHJ` 브랜치를 받을 때:

```bash
git pull origin JHJ
cd raspberry_pi
bash install.sh
```

`install.sh`는 기존 `.env`를 덮어쓰지 않습니다.

## 6. 주의

- 라즈베리파이는 memory server/PostgreSQL을 실행하지 않습니다.
- 서버가 꺼져 있거나 `MINDMATE_API_KEY`가 틀리면 기억 저장과 조회가 실패합니다.
- sherpa 한국어 모델은 약 560MB입니다. 첫 설치 때 시간이 걸립니다.
- Realtime API 사용량은 OpenAI 계정 과금 대상입니다.
