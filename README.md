# MindMate

MindMate는 음성으로 대화하고 사용자의 기억과 일정을 관리하는 앱입니다. Raspberry Pi와 노트북에서 대화할 수 있고, 휴대폰에서 같은 계정의 설정을 바꿀 수 있습니다. 자동 알림을 켜면 일정과 주변 상황을 확인한 뒤 먼저 말을 겁니다.

[전체 구조](docs/01_전체시스템구조.md) · [기능별 문서](docs/README.md) · [검증 결과](docs/09_검증결과및한계.md)

## 실행할 앱 선택

| 사용 목적 | 폴더 및 시작점 |
|---|---|
| 계정·기억·일정 API, DB와 기기 중계 | [PC 서버 설치](server/README.md) · [서버 환경 예시](.env.example) |
| 로봇에서 호출어·대화·알림과 터치 화면 사용 | [Raspberry Pi 전용 앱](raspberry_pi/README.md) · [화면 설정](raspberry_pi/kiosk/README.md) |
| 노트북에서 일반 대화 | [MindMateProduct](notebook/MindMateProduct/mindmate_app/README.md) · `notebook/MindMateProduct/Start.cmd` |
| 촬영을 위한 임시 일정과 반복 시연 | [MindMateStudio](notebook/MindMateStudio/mindmate_app/README.md) · `notebook/MindMateStudio/Studio.cmd` |
| Realtime과 Live, 기본·개인 음성 비교 | [노트북 시험 앱](notebook/pc_test_app/README.md) · `notebook/pc_test_app/Start-Laptop.cmd` |
| 카메라 장면 분석 | [노트북 GPU 워커](notebook/VLM-SETUP.txt) · `notebook/Start-Notebook-Servers.cmd` |
| 프로필·캐릭터·목소리·일정·언어·지침과 PDF 관리 | [모바일 웹](mobile/README.md) · [Android 앱](mobile/android/README.md) |

## 처음 실행할 때

1. **PC 서버**에서 Python 3.12와 PostgreSQL·pgvector를 준비합니다. 대상 DB와 자동 마이그레이션 설정을 확인한 뒤 [서버 안내](server/README.md)에 따라 시작합니다. 기기에서 접속하려면 접근을 제한한 HTTPS 주소와 계정별 키가 필요합니다.
2. **사용할 기기**에서 [노트북 환경](notebook/README.md) 또는 [Pi 설치 절차](raspberry_pi/README.md)를 따릅니다. Pi는 루트의 `src/`, `proactive/`, `gesture/`를 함께 사용합니다. 노트북 앱은 `notebook/` 안에서 독립적으로 실행합니다.
3. **선택 기능**을 준비합니다. 개인 목소리의 기본 합성 경로는 [Qwen3-TTS 1.7B](tts_experiments/cosyvoice3/README.md)입니다. 장면 분석은 노트북 GPU 워커가 PC 서버에 연결되어 있어야 합니다.
4. **모바일**에서 [웹 또는 Android 앱](mobile/README.md)을 같은 계정에 연결합니다. 웹은 Express를 거치고 Android 앱은 Python API에 직접 연결합니다.

실제 키, 계정 설정, 개인 녹음, DB 데이터, 모델 가중치와 앱 서명 키는 포함하지 않습니다. 대화 저장을 꺼도 서비스 처리에 필요한 음성·텍스트는 전송됩니다. 장면 분석은 카메라 이미지를 전송하며, 음성 대화와 웹 검색에는 비용이 발생할 수 있습니다.

## 구성과 기여

- [JHJ 개발 기록](https://github.com/johangjoo/mindmate/tree/JHJ)에서 [직접 구현한 기능](docs/02_직접개발기능.md)과 [YSI·YHS·CJS 원본 및 변경점](docs/03_팀원코드활용및변경내역.md)을 구분했습니다. [모바일 연동 이력](docs/08_모바일앱연동.md)은 별도 원본 저장소와 연결했습니다.
- [PC 시험 앱](pc_test_app/README.md)과 [배포 도구](mindmate_app/README.md)는 루트 공통 코드를 사용합니다. 음성 학습과 비교 실험은 [MindMate Lab](https://github.com/johangjoo/mindmate-lab)에 정리했습니다.
