# 저장소 및 로컬 자산 구분

## 팀 저장소 — johangjoo/mindmate, JHJ

실행 가능한 클라이언트·기억 서버·Pi UI·CosyVoice 서버·설치 스크립트와 오프라인 테스트를 관리한다.
CosyVoice 폴더명은 기존 실행 경로를 유지하기 위해 tts_experiments/cosyvoice3를 계속 사용한다.

## 개인 저장소 — johangjoo/mindmate-lab (공개)

로컬 경로: C:/Mindmate-lab

- 음성 학습, 데이터 준비, 평가·비교 스크립트와 해당 테스트.
- tts_test_program: 참조 음성 선택 및 기본/학습 모델 비교 UI.
- docs/history: 과거 연구·발표 문서와 작업 노트. 로컬 보관하며 공개 Git에는 포함하지 않는다.
- legacy: 현재 실행 경로에서 사용하지 않는 openWakeWord 학습 도구. 로컬 보관하며 공개 Git에는 포함하지 않는다.

개인 저장소에는 실험 재현에 필요한 경량 CosyVoice 런타임 소스의 분리 시점 사본도 포함한다.
양쪽 공통 런타임을 수정할 때는 변경분을 비교하여 반영한다. 자동 동기화나 독립 라이브러리 패키지는 아직 구성하지 않았다.

## Git에 넣지 않는 자산

- C:/Mindmate/.env, 가상환경, 모델, 데이터셋, 로그.
- C:/Mindmate/tts_experiments/cosyvoice3/inputs, outputs: 현재 참조 음성과 과거 학습 결과. 기존 경로를 유지한다.
- speaker_profiles/voices.json 및 실제 참조 전사: 로컬 전용. 저장소에는 voices.example.json만 제공한다.
- WSL ~/.local/share/mindmate/cosyvoice3: 모델, 공식 외부 소스, GPU 가상환경.
- C:/Mindmate-lab/tts_test_program/reference_voices, outputs: 개인 녹음 및 합성 결과.

GitHub 저장소를 나눈 것만으로 모델 용량 문제가 해결되지 않는다. 가중치는 다운로드 스크립트로 준비하고, 사용자 학습 모델은 필요할 때 별도 모델/파일 저장소를 정한다.
이번 정리는 Git 이력을 다시 쓰지 않는다. 과거 커밋에 있던 문서 파일은 이전 이력에 남는다.

## 복구 자료 (로컬 전용)

C:/Mindmate-maintenance/2026-09-12/

- before-cleanup.zip: 변경 전 경량 소스·문서·로컬 설정 백업.
- JHJ-before-cleanup.bundle: 정리 전 JHJ Git 이력.
- moves.json: 원래 위치와 이동한 위치.
- archive/: 과거 XTTS 실험과 문서 렌더링·임시 산출물.

백업에는 로컬 설정이 포함되므로 Git에 올리지 않는다. 모델·데이터의 전체 백업은 아니며, 유지한 자산은 원래 위치에 있다.
