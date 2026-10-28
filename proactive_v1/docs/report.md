# Proactive V1 개인화 개발 보고

## 2026-10-15 화면 응답과 다양한 상황 수집

- 실시간 YES/NO 버튼, 질문 ID·원래 답변 기한·중복 응답 검사, 별도 저장 작업 스레드.
- BUTTON/VOICE/TEXT 응답 방식과 USER 레이블 출처를 별도 저장. 기존 질문 직전 특징 보존.
- 연구 수집에서는 운영 규칙 NO인 움직임/작업 상황도 최소 센서 조건을 통과하면 질문. 운영/연구 예측을 분리하며 기본 운영 모드는 유지.
- 움직임 하한과 0.6/1 상한·변화 상한1 추가. 하한<상한인 2,520개 조합과 기존 설정을 시간순 검증.
- 개인화 화면에 움직임 구간별 YES/NO와 응답 방식별 개수 표시. 새 로그 스키마 2.2, 특징 스키마 3.0 유지.
- 전체 자동 테스트 **109개 통과**. 실제 Tk 버튼 클릭→동일 SQLite 질문의 YES 저장과 중복 차단을 Mock 센서/출력으로 검증. 낮은 움직임의 사용자 NO와 중간 움직임의 YES를 범위 최적화하는 합성 데이터 검증.
- 실제 사용자 데이터로 새 임계값을 적용하거나 ML 분류기를 학습한 것은 아님. Raspberry Pi 5 실기 성능 검증은 남아 있음.

## 2026-10-15 응답 누락·재질문 대기 수정

- 수집 모드의 무응답/허용 만료/재시작 대기를 저장한 수집 간격으로 변경. 운영 모드 대기는 유지.
- 질문 재생 완료 후 15초 답변 시작 기한과 최대 15초 전사 유예를 분리. 기한 이후 시작한 발화는 수락하지 않음.
- 복수 발화의 전사를 따로 추적하여 모호한/실패한 전사 하나가 다른 응답을 취소하지 않게 수정.
- 빈 전사를 인식 실패로 기록하고 음성 실행을 유지. 쉼표가 있는 명확한 답변과 일부 자연스러운 허용 표현 지원.
- 화면에 질문/전사 대기·판독 불가·인식 실패·시간 초과 및 인식 문장, 남은 시간 표시. 질문하지 않은 판단은 '질문 아님'.
- 현재 DB·수집 설정을 보존하고 실행 프로그램을 재시작. 전체 자동 테스트 **100개 통과**. 새로운 실제 사용자 발화의 인식 정확도는 별도 확인 필요.

## 2026-10-15 멀티모달 3.0 추가 결과

- `perception.py`: MobileNet SSD 몸·사물 검출, HOG fallback, 초당 화면 움직임, 파형 분류.
- `semantic.py`: MediaPipe Pose Lite 자세 추정, LiteRT YAMNet 환경음 관측.
- `models.py`, `features.py`, `context.py`, `laptop_sensors.py`, `laptop.py`: 3.0 특징과 UNKNOWN/최신성, 실장치 연결.
- `config.py`, `settings.json`, `predictor.py`, `calibration.py`: 움직임/변화량 차단과 405개 조합 최적화.
- `agent.py`, `permission.py`, `personalization.py`: 수집 전용 짧은 간격, 명시적 연속 시험 후보, 재생 직전 움직임 최신성 확인.
- `dashboard.py`, `dashboard_data.py`, `tuning_panel.py`: 실시간 특징·3.0 기록 필터·움직임 임계값·연속 연구 수집 표시.
- `setup_models.py`, `model_manifest.json`, `requirements-perception.txt`, `laptop_settings.json`: 모델 재설치, 고정 해시, 선택 런타임/설정.
- `tests/test_multimodal.py`: 11개 새 테스트. 기존 80개를 포함한 **91개 전체 통과**. 장치/API는 자동 테스트에서 사용하지 않음.
- 별도 실제 노트북 검사: 3초 동안 영상 13프레임·마이크 28블록 수신, SSD/Pose/YAMNet 로딩 정상. 이 검사에서는 사람/얼굴 미검출. 원본 저장/클라우드 전송 없음.
- 모델별 합성 입력 추론도 실행. 실제 사람·환경음 분류 정확도, Pi 속도, 새 실장치 사용자 YES/NO 응답은 이 작업에서 평가하지 않음.
- 모든 변경은 proactive_v1 내부. 기존 사용자 DB와 다른 모듈/미커밋 변경은 보존.

최신 사용법·쉬운 구조도·기술 근거·배포 제한은 [멀티모달 수집 설명](multimodal.md)을 참고합니다. 아래는 이전 얼굴 전용 2.0 작업 기록입니다.

## 구현 결과
- 실제 사용자 YES/NO와 질문 재생 직전 Feature를 정제하는 데이터셋 구성.
- 세 규칙 임계값 Grid Search, 시간순 70/30 분할, 분석창 길이의 경계 표본 제외.
- 자료 부족/검증 실패 시 적용 차단. 자료 hash/환경/버전 변경 시 재검증.
- 수집 모드의 5/10/20초 배정, 질문 간격, 기존 거절/미응답 대기 유지.
- Tk 화면에서 수집 설정, 자동 탐색, 수동 조합 검증, 적용, 버전 복원.
- 정책과 보고서를 기존 SQLite에 저장. 다음 Agent tick부터 반영.
- 수집 시험 후보는 화면에서 명시적으로 추가하며 원격 기억 동기화 대상에서 제외.

## 변경 파일
신규: calibration.py, personalization.py, tuning_panel.py, docs/personalization.md.
수정: agent.py, dashboard.py, laptop.py, storage.py, tests/test_proactive_v1_pipeline.py,
README.md, docs/report.md.
삭제: docs/laptop-plan.md, runtime/verify_memory.py, runtime/verify_voice.py.
캐시 폴더 삭제는 자동 승인 검토의 정책 차단으로 실행하지 못했다.
사용자 DB/JSON 내보내기와 실장치 필수 runtime/deps는 보존했다.

## 검증
- 기존 venv의 unittest discover: **80 tests OK**.
- 기본 Python의 pytest: **79 passed, 1 skipped, 5 subtests passed**.
- 실제 Tk 창 + 합성 데이터: 수집 설정 → 검증 → 적용 → 복원, 버튼 상태와 하단 표시 확인.
- Mock 통합 데모: WAIT → ASK_PERMISSION → NO/대기 → ASK_PERMISSION → YES → INTERVENE → IGNORE.
- Python 24개 파일 AST 구문 검사 통과.
- 읽기 전용 코드 검토 후 시험 후보의 원격 기억 오염 경로 수정 및 회귀 테스트 통과.
- 이번 작업에서 MindMate 전체 테스트/lint/typecheck는 실행하지 않았다.
- 이번 변경의 실제 카메라/마이크/API 비용 호출은 하지 않았다. 장치 경계는 Mock으로 검증했다.

## 실제 사용자 자료의 현재 상태
laptop-trial.sqlite3 읽기 전용 확인 시 새 학습 기준에 맞는 질문은 YES 1개, NO 0개였다.
미평가 4개와 이전 특징 버전 1개는 제외되었다. 실제 개인화 최적값/성능이 확보됐다고 보고하지 않는다.
운영 임계값이나 수집 모드를 자동으로 적용하지 않았다. 데이터 부족 상태가 화면에 표시된다.
시험 데이터로 검증 통과 및 실패/적용/복원을 검증한 것과 실제 사용자 학습 상태를 구분한다.

## 실행
```powershell
cd D:\Mind\mindmate
.\proactive_v1\run_laptop.ps1 --preview --trial-reminder
.\venv\Scripts\python.exe -m proactive_v1 --dashboard --db runtime/laptop-trial.sqlite3
.\venv\Scripts\python.exe -B -m unittest discover -s proactive_v1/tests -v
```
이전 Agent 프로세스는 재실행해야 새 정책 기능이 반영된다. 화면의 저장 버전과 Agent 반영 버전을 비교한다.

## 연동 및 한계
기존 기억 Adapter와 음성 출력은 재사용한다. 원격 기억 서버 상태는 이번 작업에서 재검증하지 않았다.
얼굴은 Haar 정면 얼굴 검출이며 미검출은 UNKNOWN이다. 사용자 신원/자세/집중도를 인식하지 않는다.
개인별 자료를 섞지 않도록 사용자별 DB를 사용해야 한다. 기본 프로필은 laptop-face-v2만 학습 대상으로 한다.
수집 자료는 질문 가능한 일부 상황에 편향되어 있다. 오프라인 검증 개선은 전체 상황의 성능 보장이 아니다.
3일/40개/80% 등은 초기 운영 하한이며, 실제 사용자 데이터와 이후 날짜의 평가로 계속 점검해야 한다.
수집 후보가 없으면 질문하지 않는다. 수집 시험 후보는 전달 후 수동으로 새로 추가할 수 있다.
구조와 모델/기술 선택 근거는 [개인화와 코드 구조](personalization.md)를 참고한다.


## 2026-10-15 상체 문맥·별도 평가 업데이트

- MediaPipe Lite 6상체 관절, 어깨 폭/시간 정규화, 가림/공백/다중 사람 초기화와 상태 hysteresis/dwell을 구현했습니다. 0.5초 추론 간격과 2초 상태 확정은 JSON에서 설정합니다. 지속시간은 상수 크기 상태로 관리합니다.
- Feature 4.0, 실장치 profile laptop-pose-v4, 파이프라인 로그 3.0을 사용합니다. 실제 활동 의도는 추정하지 않습니다.
- 운영 판단의 상체 움직임 차단, 자세 전환 직후 대기, 움직임→정지 전환 시 질문 후보 판단을 연결했습니다. 관절 누락은 UNKNOWN이며 기존 규칙 fallback은 유지합니다.
- 허락/질문 타이밍/알림 타이밍/도움 여부를 각각 저장합니다. GUI 선택 기록 평가와 차원별 JSONL 내보내기를 추가했습니다. 저장은 thread에서 수행합니다.
- 최초 snapshot과 재생 직전 snapshot은 독립 필드입니다. 취소된 재생 재검사도 기록합니다. 최적화는 재생 직전 snapshot과 인과 순서를 검증합니다.
- 기존 실사용 DB, 수집 라벨, 실행 중인 프로세스를 수정하거나 재시작하지 않았습니다. 새 코드는 다음 실행에서 반영됩니다.
- Mock 기반 자동 테스트는 총 117개이며 카메라/API 없이 실제 Tk 평가 저장/반복 저장, 30분 가상 상태, 관절 가림과 sparse 최신성, 전환, 로그 순서, 별도 레이블 및 내보내기를 포함합니다. Raspberry Pi 5 실장치 성능이나 사용자 활동 분류 정확도는 측정하지 않았습니다. 실제 Pi에서 ARM 패키지/카메라/열/속도와 움직이는 로봇 카메라를 검증해야 합니다.
