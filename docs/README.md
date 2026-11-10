# 개발 문서

| 문서 | 내용 |
|---|---|
| [architecture.md](architecture.md) | 실제 모듈별 책임, 외부 Memory 서버와 로컬 DB |
| [setup.md](setup.md) | 앱/GPU 환경, 설정과 모델 준비 |
| [testing.md](testing.md) | 환경별 회귀, 장치 검증의 경계, 기존 실패 |
| [proactive-v1.md](proactive-v1.md) | 단일 사진 규칙과 JHJ Task 날짜 기반 직접 알림 |
| [task-reminders.md](task-reminders.md) | V1/V2 공통 Task·중요도·알림 시각·전달 이력 |
| [replay-validation.md](replay-validation.md) | 촬영 없이 진행한 실제 GPU·음성·영상 재생 검증 |
| [visual-intent.md](visual-intent.md) | V2의 동작과 성능·음성 한계 |
| [proactive_v2/README.md](../proactive_v2/README.md) | **V2 시작점**: 기기/GPU PC 역할, 모듈 책임, V1 의존성, 설정·테스트 |
| [proactive_v2/DEVICE.md](../proactive_v2/DEVICE.md) | Raspberry Pi 기기와 GPU PC 실행, PIR·데이터 보관, 장애 처리 |
| [제3자 고지](../THIRD_PARTY_NOTICES.md) | vendor 라이선스·모델 출처·미결 배포 권한 |

공용 Agent의 [proactive_v1](../proactive_v1/README.md) 문서는 기존 허락 질문 실험의 세부 CLI를 보존한다. 아바타와 독립 앱은 공개 파이프라인에서 제외했다. 과거 측정이 현재 성능 보장을 뜻하지는 않는다.

개별 참가자의 시각·동작·경로가 담긴 루트 연구 보고서, 실행 JSONL/SQLite, 녹화·음성 원본, 개발 세션 계획은 로컬에 보존하고 공개 후보에서 제외한다. 공개 요약에는 재현 구조와 한계를 남기고 개인 원본 이미지/오디오를 넣지 않는다. 원본을 다시 공개하려면 별도 내용 검토가 필요하다.
