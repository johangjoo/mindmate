# 호출어 모델

저장소 루트에서 사용하는 모델만 선택해 내려받는다. 모델 가중치는 Git에 포함하지 않는다. 다운로드에는 외부 연결이 필요하다.

| 용도 | 설치 | 설치 후 확인 |
|---|---|---|
| Pi 신규 설치 및 Windows 전시 앱 | `python tools/download_korean_model.py --model 174m` | `python tools/download_korean_model.py --model 174m --verify-only` |
| PC 기본 프로필 및 기존 설치 | `python tools/download_korean_model.py --model 2024` | `python tools/download_korean_model.py --model 2024 --verify-only` |

174M의 INT8 모델 세 파일과 토큰 파일을 고정된 체크섬으로 검증한다. 기존 경로에 파일이 잘못 들어 있으면 별도 백업 후 재설치한다. [Pi 설치](../raspberry_pi/README.md)와 [프로필 설정](../settings/README.md)을 참고한다.
