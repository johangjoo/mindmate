# 시험 앱 프로필

`assistant_profile.pc.example.json`을 같은 폴더의 `assistant_profile.pc.json`으로 복사한다. `notebook/.env`에서 `MINDMATE_PROFILE=pc`를 사용한다.

| 필드 | 설정 |
|---|---|
| `input_device`, `output_device` | 기본 장치는 `default`. 장치명은 `tools/list_audio_devices.py`로 확인 |
| `voice`, `language` | 기본 음성과 언어. 계정에서 지정한 값도 확인 |
| `wake_engine`, `wake_model_path` | 인식 엔진과 노트북 기준 모델 폴더 |
| `wake_phrases`, `wake_aliases` | 감지 후보와 대표 호출어 |
| `wake_debounce_seconds`, `awake_idle_seconds` | 재감지 방지 시간과 무응답 종료 시간(초) |

일반 앱과 촬영 앱의 실행 설정은 [노트북 안내](../README.md)에서 구분한다. 계정이나 장치별 실제 설정은 Git에서 제외한다.
