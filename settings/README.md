# Settings

실행 프로필 JSON 파일을 보관합니다.
`MINDMATE_PROFILE` 환경 변수로 어떤 프로필을 로드할지 결정합니다.

---

## 파일 목록

| 파일 | 용도 |
|------|------|
| `assistant_profile.json` | 기본 프로필 (프로필 미지정 시 사용) |
| `assistant_profile.pc.json` | PC 개발·테스트용 프로필 |
| `assistant_profile.pi.json` | 라즈베리파이 배포용 프로필 |

---

## 주요 필드 설명

| 필드 | 설명 |
|------|------|
| `name` | 어시스턴트 표시 이름 |
| `voice` | OpenAI Realtime 음성 ID |
| `language` | 응답 언어 코드 (`ko`) |
| `wake_engine` | wakeword 엔진 선택. `sherpa` / `porcupine` |
| `wake_phrases` | 기본 호출어와 기기에서 비교할 발음 후보 |
| `wake_aliases` | 감지 결과로 반환할 대표 이름 |
| `wake_model_path` | sherpa 엔진 모델 디렉토리 경로 (프로젝트 루트 기준) |
| `wake_sensitivity` | 감지 임계치 (sherpa: 0~1) |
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
  "wake_phrases": ["마인드메이트야", "마인드메이트"],
  "wake_model_path": "models/icefall-asr-ko-streaming-zipformer-174m",
  "wake_sensitivity": 1.0
}
```

- 기본 호출어는 `마인드메이트야`입니다. 계정에 한글 2~12자로 등록한 로봇 이름이 있으면 해당 이름과 서버가 제공한 발음 후보를 사용합니다.
- `wake_sensitivity: 1.0` = 텍스트에 완전히 포함될 때만 감지 (오탐 최소화)

---

## 프로필 전환

```powershell
# PC 프로필로 실행
$env:MINDMATE_PROFILE = "pc"
python src/main.py

# Pi 프로필로 실행
$env:MINDMATE_PROFILE = "pi"
python src/main.py
```

---

## 참고

- `src/config.py`가 이 폴더의 JSON을 읽어 `AssistantProfile` 객체로 변환합니다.
- `wake_engine: "sherpa"` 사용 시 `models/` 폴더에 한국어 모델이 있어야 합니다.
  [프로필별 모델 설치 및 검사](../models/README.md)

## 공개용 기본값과 로컬 설정

배포 프로필은 기본 오디오 장치를 사용한다. 전시 앱의 배포 검사는 기본 Pi 프로필의 SHA-256을 확인한다. 고정된 기본 파일을 직접 편집하면 배포 검사가 실패한다.
Pi별 장치명과 호출어 경로는 `raspberry_pi/setup.sh`가 생성하는 `settings/assistant_profile.pi.local.json`에서 변경한다. 이 파일과 인증정보는 커밋하지 않는다. 모델 선택과 설치는 [Pi 안내](../raspberry_pi/README.md)를 참조한다.
