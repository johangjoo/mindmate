# MindMate · JHJ 개발 기록

PC 서버, 노트북 앱, Raspberry Pi 전용 앱을 연결한 과정과 팀원별 기여를 정리한 브랜치입니다. 모바일 웹과 Android 소스를 포함한 최종 통합본은 [main](https://github.com/johangjoo/mindmate/tree/main)에 있습니다.

## JHJ에서 구현한 부분

- [음성 대화](docs/05_음성대화및개인목소리.md)에서 호출어 감지, 입력 버퍼, 도구 실행, 개인 목소리 합성, 재생 완료와 STOP 처리를 연결했습니다.
- [기억과 일정](docs/04_기억시스템.md)은 계정별로 처리합니다. 대화가 끝난 뒤 기억을 정리하고, 다음 대화에서 처리 대기 중인 내용도 참고할 수 있게 했습니다.
- [먼저 말하기](docs/06_선제발화및상황판단.md)는 일정과 사용자의 상태를 확인한 뒤 장면 분석을 요청합니다. 전달 직전에 인원과 일정 변경 여부를 다시 확인합니다.
- [노트북](notebook/README.md)에는 시험·일반·촬영 앱을 분리하고 장면 분석 워커를 추가했습니다. [Raspberry Pi](docs/07_라즈베리파이통합.md)에는 호출, 음성 대화, 제스처와 터치 화면을 연결했습니다.

[기능별 구현 파일](docs/02_직접개발기능.md) · [전체 시스템 구조](docs/01_전체시스템구조.md)

## 팀원 원본과 적용 범위

| 원본 | 가져온 부분 | JHJ에서 변경한 부분 |
|---|---|---|
| [YSI](https://github.com/johangjoo/mindmate/tree/YSI) | 대화 도구, V3·V3.5 장면 판단 | 실시간 도구 호출, PC 중계, 노트북 워커 및 알림 조건에 연결 |
| [YHS](https://github.com/johangjoo/mindmate/tree/YHS) | 일정 정리 | 대화 종료 후 처리와 시각 해석을 연결하고 기억 처리와 분리 |
| [CJS](https://github.com/johangjoo/mindmate/tree/CJS) | 손바닥 STOP 판정 | 카메라 프레임 공유, 손바닥 유지 시간과 대화 중단 처리에 적용 |
| [YHS 모바일 원본](https://github.com/yhs5476/mindmatemobileapp) | 모바일 앱 기반 | 계정·프로필·일정·목소리·문서와 Android 연동을 보완해 [main/mobile](https://github.com/johangjoo/mindmate/tree/main/mobile)에 통합 |

[원본 커밋과 변경 내역](docs/03_팀원코드활용및변경내역.md) · [모바일 연동](docs/08_모바일앱연동.md)

## 설치와 확인

1. [PC 서버](server/README.md)의 Python 환경과 PostgreSQL을 준비하고 [.env.example](.env.example)을 참고해 로컬 설정을 만듭니다. 자동 마이그레이션을 사용하면 서버 시작 시 DB에 변경이 생깁니다.
2. [노트북 앱과 VLM](notebook/README.md) 또는 [Pi 전용 앱](raspberry_pi/README.md)을 준비합니다. [PC 시험 앱](pc_test_app/README.md)과 [일반·촬영 배포 도구](mindmate_app/README.md)의 실행 경로는 구분되어 있습니다.
3. [검증 결과와 한계](docs/09_검증결과및한계.md)를 확인합니다. 기기별 키, 개인 음성, 모델 가중치와 실제 계정 데이터는 별도로 준비해야 합니다.

음성 대화와 웹 검색에는 비용이 발생할 수 있습니다. 장면 분석을 켜면 카메라 이미지가 분석 서버로 전송됩니다.

[문서 목차](docs/README.md) · [음성 학습·비교 실험](https://github.com/johangjoo/mindmate-lab)
