# 문서 목차

모바일 통합 소스는 [main](https://github.com/johangjoo/mindmate/tree/main/mobile), 개발 경위는 [JHJ](https://github.com/johangjoo/mindmate/tree/JHJ)에서 확인한다.

- [전체 시스템 구조](01_전체시스템구조.md)
- [JHJ 개발 및 통합 작업](02_직접개발기능.md)
- [팀원별 원본과 변경 내역](03_팀원코드활용및변경내역.md)
- [기억과 일정](04_기억시스템.md)
- [음성 대화와 개인 목소리](05_음성대화및개인목소리.md)
- [먼저 말하기와 상황 판단](06_선제발화및상황판단.md)
- [Raspberry Pi 전용 앱](07_라즈베리파이통합.md)
- [모바일 앱과 계정 연동](08_모바일앱연동.md)
- [검증 결과 및 한계](09_검증결과및한계.md)

## 실행과 구조

| 문서 | 확인할 내용 |
|---|---|
| [프로젝트 README](../README.md) | 기기별 역할, 설치 순서와 실행 경로 |
| [현재 상태](../HANDOFF.md) | 적용 범위, 검증 항목과 남은 실사용 확인 |
| [서버 안내](../server/README.md) | 인증·API·DB 준비와 마이그레이션 |
| [최신 노트북 앱](../notebook/README.md) | 일반·촬영·시험 앱과 VLM 워커 |
| [루트 PC 시험 앱](../pc_test_app/README.md) | 루트 코드의 PC 시험 경로 |
| [Raspberry Pi](../raspberry_pi/README.md) | 장치 준비, 설정, 실행·업데이트 |
| [Pi 화면](../raspberry_pi/kiosk/README.md) | 터치 화면과 실행 구성 |
| [서버와 저장소 안내](전체발표/2026-09-21_프로젝트운영_서버와저장소안내.md) | 서비스 연결과 저장소 구분 |
| [설정 예시](../.env.example) | 실제 키·개인 설정을 제외한 환경 변수 |

루트 PC/Pi와 `notebook/`은 각각 환경을 준비하는 실행 루트입니다. 같은 저장소에 있어도 환경·설정이 자동 공유되지 않습니다. DB 초기화·마이그레이션과 기억 캐시 재구성은 실제 쓰기를 일으킬 수 있으므로 읽기 점검과 구분합니다.

## 기억·일정·먼저 말하기

| 문서 | 확인할 내용 |
|---|---|
| [기억 시스템 구조](기억/2026-09-21_기억시스템연구_구조와작업인계.md) | 사용자 공통 기억, 원문·검색·정리 정책, 일정 처리와의 관계 |
| [선제개입 실행·검증](선제개입/통합_실행과검증.md) | 일정·허용 시간·센서·장면 판단, JHJ/YSI 판정 |
| [손바닥 STOP](../gesture/README.md) | 카메라·모델 준비, 중단 조건과 시험 범위 |

일반 기억의 5세션 정리와 저장 대화 종료 후 일정 처리는 다른 경로입니다. 원문 저장, 일정 반영, 기억 정리의 성공을 같은 상태로 처리하지 않습니다. 모바일 앱은 별도 저장소에서 관리하며 여기에는 공통 서버 API가 포함됩니다.

## 음성 실행과 연구

| 문서 | 확인할 내용 |
|---|---|
| [CosyVoice·Qwen 실행](../tts_experiments/cosyvoice3/README.md) | GPU 환경, 모델·참조 준비, 인증 API와 스트리밍 |
| [MindMate Voice Lab](https://github.com/johangjoo/mindmate-lab/blob/6f8afe3a17d5512063b9785439e718cd2b3d5935/README.md) | 제품과 분리된 CosyVoice 실험 도구 |
| [학습·비교 방법](https://github.com/johangjoo/mindmate-lab/blob/6f8afe3a17d5512063b9785439e718cd2b3d5935/tts_experiments/cosyvoice3/README.md) | 녹음 준비, 단일 화자 학습, 지연·RTF·CER·화자 유사도 평가 설계 |
| [기본·학습 모델 비교 코드](https://github.com/johangjoo/mindmate-lab/blob/6f8afe3a17d5512063b9785439e718cd2b3d5935/tts_experiments/cosyvoice3/scripts/compare_models.ps1) | 동일 참조·평가 문장과 반복 조건 |
| [초기 CosyVoice 결과](https://github.com/johangjoo/mindmate-lab/blob/6f8afe3a17d5512063b9785439e718cd2b3d5935/tts_experiments/cosyvoice3/RESULTS.md) | 2026-08-02 측정 환경·수치·한계 |

CosyVoice 10 epoch 개인 모델의 제품 적용 기록과 공개 초기 측정은 다른 자료입니다. 초기 결과는 공식 예제의 중국어 참조 음성을 사용했으며 현재 한국어 개인 모델의 음질이나 전체 대화 지연을 나타내지 않습니다. Qwen 제품 실행 코드는 이 저장소에 있지만 로컬 Qwen 비교 UI 추가분은 위 고정 lab 커밋에 포함되지 않습니다.

lab 링크는 2026-12-03 GitHub에서 확인한 `6f8afe3` 커밋을 가리킵니다. 제품과 lab의 공통 런타임은 자동 동기화되지 않습니다. 개인 음성·전사·가중치·데이터셋·생성 음원과 과거 발표 원본은 게시하지 않습니다.

## 검증 읽는 방법

- 모의 API·오디오·화면 검사는 계약과 실패 처리를 확인합니다. 실제 GPU 합성·마이크·스피커·센서 검증과 구분합니다.
- API 요청부터 첫 PCM, 전체 수신, 사용자 발화 종료부터 실제 재생까지는 다른 시간입니다.
- 연구 설계·도구의 존재, 실행 성공, 비교 성능, 사용자 효과를 구분합니다.
- 게시용 통합 검사 결과와 실사용 미확인 범위는 [현재 상태](../HANDOFF.md)에서 확인합니다.
