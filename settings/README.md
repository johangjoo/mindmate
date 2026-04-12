# Settings

실행 프로필 JSON 파일을 보관합니다.
`MINDMATE_PROFILE` 환경 변수로 어떤 프로필을 로드할지 결정합니다.

---

## 파일 목록

| 파일 | 용도 |
|------|------|
| `assistant_profile.json` | 기본 프로필 (프로필 미지정 시 사용) |
| `assistant_profile.pc.json` | PC 개발·테스트용 프로필 |
| `assistant_profile.pi.json` | **라즈베리파이 배포용 프로필 (현재 기본)** |
| `wakeword_training_request.json` | wakeword 학습 요청 예시 |

---

## 주요 필드 설명

| 필드 | 설명 |
|------|------|
| `name` | 어시스턴트 표시 이름 |
| `voice` | OpenAI Realtime 음성 ID |
| `language` | 응답 언어 코드 (`ko`) |
| `wake_engine` | wakeword 엔진 선택. `sherpa` / `openwakeword` / `porcupine` |
| `wake_phrases` | 감지할 호출어 목록. 연음 변형을 모두 등록 |
| `wake_aliases` | 감지 결과로 반환할 대표 이름 |
| `wake_model_path` | sherpa 엔진 모델 디렉토리 경로 (프로젝트 루트 기준) |
| `wake_sensitivity` | 감지 임계치 (sherpa: 0~1, openwakeword: 낮을수록 민감) |
| `wake_debounce_seconds` | 감지 후 재감지 방지 대기 시간 (초) |
| `awake_idle_seconds` | 호출 후 무응답 시 자동 종료까지 대기 시간 (초) |
| `input_device` | 마이크 장치명 (`"default"` 또는 장치 이름) |
| `output_device` | 스피커 장치명 |
| `instructions` | Realtime 세션 기본 지시문. DB 프로필이 있으면 동적으로 덮어씀 |

---

## 현재 Pi 프로필 (`assistant_profile.pi.json`)

```json
{
  "wake_engine": "sherpa",
  "wake_phrases": ["진석", "진석아", "진서가", "진스기", ...],
  "wake_model_path": "models/sherpa-onnx-streaming-zipformer-korean-2024-06-16",
  "wake_sensitivity": 1.0
}
```

- `wake_phrases`에 연음 변형(진석아 → 진서가 등)을 포함하여 인식률을 높입니다.
- `wake_sensitivity: 1.0` = 텍스트에 완전히 포함될 때만 감지 (오탐 최소화)

---

## 프로필 전환

```powershell
# PC 프로필로 실행
set MINDMATE_PROFILE=pc
python src/main.py

# Pi 프로필로 실행
set MINDMATE_PROFILE=pi
python src/main.py
```

---

## 참고

- `src/config.py`가 이 폴더의 JSON을 읽어 `AssistantProfile` 객체로 변환합니다.
- `wake_engine: "sherpa"` 사용 시 `models/` 폴더에 한국어 모델이 있어야 합니다.
  → `python tools/download_korean_model.py` 로 다운로드
