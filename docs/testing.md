# 테스트와 검증 범위

## 2026-11-08 V2 focus_aware

기본 V2에 집중 근거 판단을 추가했다. 새 `test_focus_aware.py`는 CASUAL 활동의 직접 알림과
전달 중복 방지, FOCUSED/UNKNOWN 차단, attention 형식, 기존 5필드 호환, 예약/최종 PCM 직전
집중 재개, 사용자 발화·부재·다중 인물·DND·pause·만료, 작은/큰 장면 변화와 permission 호환을 확인한다.

현재 로컬 설치에서 실행한 앱·Task·메모리 회귀: **481 passed, 160 subtests passed**.
연구 테스트는 기존 연구 전용 환경과 프로젝트 내부 임시 경로에서 **118 passed**.
독립 코드 리뷰에서 필수 수정 사항은 발견되지 않았다. 새 정책의 실제 오개입률 검증은 별도다.
가벼운 집안일의 프롬프트 보완 후 마지막 앱 재실행은 **480 passed, 1 skipped, 160 subtests passed**였다.
생략은 기존 Tk/GUI 환경 검사이며 새 기능 테스트 실패는 없다.

### 실제 로컬 GPU 확인

기존 공개 사진 2개와 보관된 휴대폰 사용 2개·옷 접기 1개를 최장 변 640px로 입력했다.
공개 사진은 동일 사진을 세 시점에 넣었고, 보관 장면은 원래 세 시점 영상을 사용했다.
Qwen3-VL-4B NF4, 실제 worker의 focus_aware 설정을 사용했으며 결과는 다음과 같다.

| 입력 | 최종 모델 판단 |
|---|---|
| 타이핑 | FOCUSED / WAIT |
| 소파 휴식 | CASUAL / ASK_PERMISSION |
| 휴대폰 사용 두 장면 | 각각 CASUAL / ASK_PERMISSION |
| 옷 접기 | CASUAL / ASK_PERMISSION |

최종 5회 추론은 3.89–4.58초였고 형식 오류·토큰 제한 도달이 없었다.
이는 모델 추론 시간이며 음성 시작까지의 전체 지연이 아니다. 초기 프롬프트는 옷 접기를
FOCUSED로 분류해, 반복 손동작만으로 강한 집중을 단정하지 않도록 보완한 뒤 같은 입력으로 재확인했다.
따라서 이 사례들은 개발 중 확인한 예시이며 독립 평가 정확도·오개입률로 사용할 수 없다.
첫 시험의 원본 휴식 사진은 8MiB 전송 한도에 걸려 카메라 수준 해상도로 축소해 재실행했다.
모델은 정상 종료했고 GPU 메모리 0MiB를 확인했다. 신규 촬영·유료 API·음성 출력은 하지 않았다.
로컬 기록: `proactive_v1/runtime/focus-aware-20261108/gpu-smoke.json`.

```powershell
$env:PYTHONPATH='D:/Mind/mindmate/proactive_v1/runtime/deps;D:/Mind/mindmate/mem_proactive/src'
.\venv\Scripts\python.exe -m pytest -q tests proactive_v1/tests mem_proactive/tests --tb=short
```

연구 suite는 `experiments/activity_recognition/.venv/Scripts/python.exe`로
`experiments/activity_recognition/tests`를 실행하고, `--basetemp`에는
`experiments/activity_recognition/.tmp` 안의 새 전용 디렉터리를 지정한다.
이때 PYTHONPATH에 `proactive_v1/runtime/vlm-deps`와 `proactive_v1/runtime/deps`를 포함한다.

이 로컬 체크아웃에서 bare pytest는 runtime에 설치된 제3자 라이브러리 테스트까지 수집해 실패했다.
runtime을 제외한 단일 기본 환경 실행에도 torch 누락 1건과 연구용 임시경로 제한 6건이 있었으며,
위 전용 환경/경로로 앱과 연구 suite를 분리 실행해 모두 통과했다. 이 환경 문제를 제품 코드 수정으로
해결했다고 주장하지 않는다. 새 원격 API·카메라·마이크·스피커 시험은 실행하지 않았다.

## 이전 검증 기록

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
실장치 인식 정확도와 실제 음성 발화 지연은 자동 회귀만으로 검증되지 않는다.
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

## GPU PC ↔ 기기 전송 회귀

`test_remote_intent.py`는 localhost HTTP 서버를 실제로 띄우고 GPU만 가짜 모델로 대체해 인증·프레임 제한·정책/요청 매칭·모델 장애·초기 로딩 시간 초과를 검증한다. `test_device_recovery.py`는 모델/센서/음성 복구와 종료, 로그 순환을 검사한다. `test_device_runtime.py`는 GPU 없는 import와 자체 음성 세션 상태 연결을 검사한다.

2026-11-09 별도로 실제 Qwen GPU worker와 localhost HTTP 전송을 연결했다. 저장된 타이핑/소파 영상에서 각각 FOCUSED/WAIT와 CASUAL/ASK를 받았고 왕복 약 6.05초/4.53초였다. 실제 기기 카메라·음성 출력·LAN 연결 시험은 포함하지 않았다. 배치/남은 검증은 [기기 실행 안내](proactive-device.md)를 참고한다.

최종 코드 검증 결과:

- 앱·proactive·memory: `504 passed, 1 skipped, 160 subtests passed`. 생략은 `test_proactive_v1_pipeline.py:219`의 GUI 표시 환경 확인이다.
- 연구 코드: `118 passed`. 첫 실행에서는 `test_guided_ui.py::test_controller_write_failure_stops_capture_and_keeps_cleanup_callback`이 Tk 테마 파일 로딩 오류로 실패했다(`117 passed, 1 failed`). 해당 파일이 실제 존재함을 확인하고 코드 수정 없이 전체 연구 테스트를 재실행해 통과했다. 로컬 Tk 환경의 간헐 실패는 남아 있다.
- 변경 Python 파일 compileall, 기기/PC 명령 `--help` 확인 완료. 실제 기기 하드웨어와 새 환경 패키지 설치는 검증 범위 밖이다.
