# 현재 상태 — 2026-09-12

## 구현

- 기억 서버: FastAPI + PostgreSQL/pgvector. 원문 → fact → 정책 → 캐릭터별 섹션 → memory-pack.
- 클라이언트: memory-pack, sessions/extract, recall-detail 엔드포인트 연결.
- 음성: Realtime 직접 출력 / CosyVoice HTTP PCM 출력 선택, 중단 및 짧은 발화 처리.
- CosyVoice: FunAudioLLM/Fun-CosyVoice3-0.5B-2512, WSL2/Linux NVIDIA GPU 런타임.
- Pi 디스플레이: 정적 캐릭터 UI와 자동실행 스크립트. 음성 상태 실시간 연동은 아직 후속 작업.
- 웨이크워드: sherpa 기본, porcupine 선택. openWakeWord 학습 도구는 개인 저장소 legacy로 이동.

## 우선 작업

1. 실제 한국어 음성 품질·첫 출력 지연·중단 응답을 측정한다.
2. 사용자 선호 음성과 캐릭터 역할을 분리하는 설정을 설계한다.
3. 선제 대화에 필요한 장기 선호·최근 맥락·만료되는 거절 상태를 연결한다.
4. 고정 규칙 / 상황 인식 / 상황 인식+기억 조건을 비교한다.

6월의 기억 평가는 제한된 자체 실험이다. 과거 자료의 T3와 T3R 표기를 구분하고, 전체 벤치마크 정확도로 일반화하지 않는다.
현재 기본 음성 경로는 전체 응답 텍스트를 받은 뒤 TTS를 호출하므로, 모델 자체 스트리밍 지원과 전체 대화 지연을 구분한다.

## 작업 기준

현재 실행·API 안내는 README.md, docs/ENDPOINTS.md, server/main.py를 기준으로 확인한다.
과거 노트와 연구 문서는 mindmate-lab/docs/history에 보관하며 현재 구현 명세로 사용하지 않는다.
모델·참조 음성·개인 설정은 로컬 파일이다. 새 환경에서는 다운로드 및 참조 음성 설정을 먼저 진행한다.
