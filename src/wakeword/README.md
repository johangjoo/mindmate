# Wakeword

이 폴더는 wakeword 감지 엔진 추상화와 실제 구현을 담고 있습니다.

## 파일 설명

- `factory.py`: 프로필 설정(`wake_engine`)에 따라 감지기 구현을 선택
- `sherpa_detector.py`: **sherpa-onnx 한국어 스트리밍 ASR 기반 감지기 (현재 기본)**
- `porcupine_detector.py`: Porcupine 기반 감지기 (Picovoice 접근 키 필요)

---

## 호출어 감지

기본 호출어는 `마인드메이트야`입니다. Pi와 Windows 전시 앱은 대기 중에 서버의 로봇 이름과 발음 후보를 확인합니다. 한글 이름은 받침에 따라 ‘아’ 또는 ‘야’를 붙여 부르세요. 지원하지 않는 이름이면 기본 호출어를 씁니다.

Sherpa는 16 kHz 마이크 입력을 200 ms씩 기기에서 인식합니다. 인식기에 대표 호출어만 강조하고, 일치 여부는 추가 발음 후보까지 비교합니다. 호출이 감지되면 대화가 시작되며 음성이 Realtime API로 전송됩니다.

## 모델 준비

저장소 루트에서 해당 프로필에 맞는 명령을 실행하세요. 모델 파일을 내려받으려면 인터넷 연결이 필요합니다.

| 프로필 | 설치 | 내려받지 않고 확인 |
|---|---|---|
| Pi 기본값, Windows 전시 앱 | `python tools/download_korean_model.py --model 174m` | `python tools/download_korean_model.py --model 174m --verify-only` |
| PC 기본값 | `python tools/download_korean_model.py --model 2024` | `python tools/download_korean_model.py --model 2024 --verify-only` |

[설치와 체크섬 확인](../../models/README.md) · [프로필 설정](../../settings/README.md)

## 검사

마이크와 모델 없이 호출어 규칙을 검사합니다.

```shell
python -m unittest discover -s tests -p test_wakeword_phrases.py
```

Windows 전시 앱에서 **호출어 감지**를 켜고 **호출어 확인**을 누르면 인식 문구를 콘솔에서 확인할 수 있습니다. 확인 창을 닫기 전까지는 호출어로 대화를 시작하지 않습니다.

PC의 2024 모델만 직접 검사하려면 다음 명령을 실행하세요. 마이크가 켜지고 인식한 글자가 터미널에 표시됩니다.

```shell
python tools/test_sherpa_wakeword.py --wakeword "마인드메이트야,마인드메이트"
```
