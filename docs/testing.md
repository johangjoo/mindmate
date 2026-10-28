# 테스트와 검증 범위

2026-10-29 촬영 없는 실제 GPU·Realtime·스피커 시험을 추가했다.
공개 사진에서는 V1/V2 모두 작업 중 WAIT, 소파 휴식 중 직접 음성 DELIVERED를 확인했다.
보관 연속 영상의 CPU 경합 비교를 거쳐 공통 시작 시 OpenCV 내부 스레드를 1개로 제한했다.
변경 후 자동 회귀는 **377 passed, 1 skipped, 55 subtests passed**이며, 실제 사용한 장치와
fixture·우회 조건·남은 한계는 [실제 재생 검증 기록](replay-validation.md)에 분리해 적었다.

2026-10-29 공통 Task 알림 변경 후 `python -m pytest -q --tb=short`:
**378 passed, 55 subtests passed**. 신규 `test_task_reminders.py` 29개는
미래 일정의 사전 알림, 중요도/시각 순서, 잘못된 설정, 중요도 하향과 전달 중복 방지,
사용자별 설정 격리, 두 버전의 같은 DB 경로와 버전 전환, V2 재생 직전 삭제/만료/상황 변경,
명시적 테스트 Task의 설정 적용과 프레임 저장을 검사한다. 최종 실행은 GUI 검사도 통과했다.
GUI 일정 fixture가 새벽 실행 시 알림 시작 전이 되던 문제를 실행 시각 기준 일정으로 수정했다.
이번 변경에서는 실제 서버 쓰기·GPU·오디오 장치·유료 모델 시험을 하지 않았다.

2026-10-28 V1/공개 파이프라인 정리에서 `python -m pytest -q`:
**349 passed, 55 subtests passed**. 실제 장치·GPU·유료 API는 테스트에서 사용하지 않았다.

V1 집중 회귀 `proactive_v1/tests/test_rule_v1.py tests/test_main_rule_v1.py`는 53개다.
단일 사진 규칙, 시간/자정 경계, date-only, 서버 완료·삭제·일정 변경, 조회 실패와
목록 포화, 최종 PCM 직전 변경/자정/발화 검사, 부분 재생 실패의 UNKNOWN 처리, 직접 출력·재생 콜백 ACK·재시작 중복, HTTP 인증/쿼리와 CLI를 검사한다.
가짜 스피커 콜백의 ACK는 실제 사용자에게 들렸다는 증거가 아니다.

기준 실행에서는 기존 GUI 2건이 실패했다. GUI 생성 실패를 기존의 환경 skip 방식으로
처리했고, GUI 버튼 테스트가 현재 시계와 고정 과거 Task 생성일을 섞던 fixture를 수정했다.
최종 위 실행에서는 GUI 검사도 실행돼 통과했다. Tk 사용 불가 환경에서는 skip될 수 있다.

## 명령

신규 환경에서는 `requirements-dev.txt`를 설치하고 저장소 루트에서 실행한다.
저장소 디렉터리 이름은 기존 패키지 테스트가 사용하는 `mindmate`를 유지한다.

```powershell
python -m pytest -q
python main.py --help
python -m compileall -q main.py db handlers proactive_v1 proactive/app experiments tests
```

기존 로컬 환경의 장치 의존성이 `proactive_v1/runtime/deps`에 있으면 그 디렉터리를
`PYTHONPATH`에 추가한다. 테스트는 자신의 임시 DB를 만들며 운영 DB/원본 프레임은 읽지 않는다.

실제 서버 배포 여부 확인과 사용자 카메라·마이크·스피커 통합 시험은 자동 회귀와 별개다.
Qwen 로딩/추론, REST 인식 정확도, 발화 지연은 이번 변경에서 새로 측정하지 않았다.
lint/typecheck와 깨끗한 환경 전체 설치는 실행하지 않았다.

## 공개 후보 검사

```powershell
python tools/publication_audit.py
git diff --cached --check
git ls-files -ci --exclude-standard
```

감사 결과는 Git 제외 `proactive_v1/runtime/publication-audit`에 저장한다.
패턴 검사는 모든 비밀/개인정보 부재를 보증하지 않는다. 기존 이력을 재작성하지 않는다.

실제 설정된 서버에 오늘 일정 GET을 한 번 수행해 정상 응답을 확인했다(0건). 실제 사용자 일정 내용을 기록하거나 Task를 생성·변경하지 않았다. 이는 장치 통합 시험이나 모든 서버 응답 변형의 검증은 아니다.
