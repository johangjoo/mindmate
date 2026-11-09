# MindMate 제스처 인식

`gesture/`는 MediaPipe로 손 랜드마크를 추출하고 Python 규칙으로 Stop sign을 판정하는 코드입니다.

📷 Picamera2 영상 프레임 전송 ➡️ 📍 MediaPipe 손 랜드마크 추출 ➡️ 🧠 Python 규칙 기반 제스처 판정

실제 연결에는 Raspberry Pi에서 Picamera2 프레임을 서버로 보내는 클라이언트와, 서버가 네트워크 요청을 받아 JPEG 프레임을 `landmark_processor.py`에 전달하는 처리 로직이 필요합니다. 이 통신 로직은 현재 제스처 판정 코드에 포함되어 있지 않습니다.

## 📂 파일 구조

아래는 제스처 판정과 MediaPipe 처리에 필요한 핵심 파일입니다. 모델 파일은 실행 전에 내려받으며 Git에는 포함하지 않습니다.

```text
gesture/
├── README.md                    # 구조, 판정 방법, 실행 환경 안내
├── requirements.txt             # MediaPipe 처리에 필요한 Python 패키지
├── landmark_processor.py        # JPEG 입력부터 랜드마크 추출 및 판정까지 연결
├── models/
│   ├── .gitignore               # *.task 모델 파일을 Git에서 제외
│   └── hand_landmarker.task     # MediaPipe 손 랜드마크 모델 (직접 다운로드)
└── gestures/
    ├── __init__.py              # 제스처 판정 함수와 결과 타입을 패키지에서 내보냄
    └── stop_sign.py             # Stop sign 규칙 판정
```

## ✋ Stop sign 판정

`landmark_processor.py`는 JPEG를 RGB 이미지로 변환한 뒤 MediaPipe Hand Landmarker로 한 손의 랜드마크를 추출하고, 결과를 `gestures/stop_sign.py`에 전달합니다. 판정기는 손의 크기나 카메라와의 거리에 덜 민감하도록 정규화된 좌표의 각도와 상대 거리를 사용합니다.

1. 손 랜드마크 21개가 있어야 합니다.
2. 엄지를 제외한 네 손가락 각각의 관절 각도가 155° 이상이고, 손끝과 손목 사이 거리가 PIP 관절과 손목 사이 거리의 1.08배를 넘어야 합니다.
3. 엄지 각도는 145° 이상이어야 하고, 엄지 끝과 검지 밑마디 사이 거리는 손바닥 크기의 0.35배를 넘어야 합니다.
4. 위 조건을 모두 만족하면 Stop sign으로 판정합니다.

## 🔁 판정 흐름

아래 그림은 MM 발화 중 Stop sign을 인식해 발화를 종료하는 목표 흐름입니다.

```mermaid
flowchart TB
    A([시작]) --> B[MM 발화 시작]
    B --> C[Picamera2 카메라 시작]
    C --> D

    subgraph LOOP[발화 중 프레임 처리 반복]
        direction TB
        D[프레임 캡처 및 서버 전송] --> E[서버에서 프레임 수신]
        E --> F[MediaPipe 손 랜드마크 추출]
        F --> G{랜드마크 21개 검출?}
        G -- 예 --> H[Python 코드로 Stop sign 판정]
        H --> I{Stop sign 감지?}
        G -- 아니오 --> J{MM 발화 중인가요?}
        I -- 아니오 --> J
        J -- 예 --> D
    end

    I -- 예 --> K[MM 발화 중단 요청]
    K --> L[MM 발화 종료]
    J -- 아니오 --> M[Picamera2 카메라 중지]
    L --> M
    M --> N([종료])
```

## 🛠️ 실행 환경

### 📷 Raspberry Pi 카메라

Picamera2는 카메라가 연결된 Raspberry Pi에 설치합니다. 최근 Raspberry Pi OS에는 이미 포함되어 있을 수 있으며, 설치되어 있지 않다면 Pi 터미널에서 실행합니다.

```bash
sudo apt update
sudo apt install -y python3-picamera2
```

Picamera2는 카메라 프레임 캡처용이며, 아래 Python 패키지와 별도로 설치합니다. 자세한 내용은 [Raspberry Pi 공식 카메라 문서](https://www.raspberrypi.com/documentation/accessories/camera-software.html)를 참고하세요.

### 🖐️ MediaPipe 처리 환경 (서버)

프로젝트 루트에서 MediaPipe 처리 환경과 모델 파일을 준비합니다.

```bash
python3.12 -m venv gesture/.venv
gesture/.venv/bin/python -m pip install -r gesture/requirements.txt
mkdir -p gesture/models
curl -fL https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task -o gesture/models/hand_landmarker.task
```

`landmark_processor.py`는 모델을 `gesture/models/hand_landmarker.task`에서 불러옵니다. 모델 파일은 `.gitignore` 규칙에 따라 Git에서 제외됩니다.
