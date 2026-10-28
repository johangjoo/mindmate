# Visual Intent 직접 발화·강도 적용 검증 보고서

## 범위와 결과

기존 `main.py --visual-intent`에 직접 발화와 Low/Medium/High 로컬 정책을 통합했다. 기본은 활성 Medium이며, 이전 실행에서 Off를 저장했다면 Off를 유지한다. 사용자 추가 지시에 따라 설정 서버/API 및 모바일 앱은 구현 범위에서 제외했다. 기존 미커밋 변경과 모델·데이터를 보존했고 commit/push/배포는 수행하지 않았다.

**자동 기능 검증은 통과했지만, 새 직접 발화의 실제 사용자 통합 시험과 5초 목표는 미검증이다.** 이전 허락 질문 실험 결과를 새 기능의 성공으로 간주하지 않는다.

## 전후 구조

이전: VLM ASK → 허락 질문 → YES/NO → YES일 때 본 알림.

현재 기본: 동일 VLM ASK → 강도 정책과 기존 안전 gate → 실제 Task/기억 기반 DIRECT 예약 → 음성 생성 → 현재 설정·후보·안전 재검사 → 실제 DAC 시작 → 출력 drain ACK. DIRECT는 permission probe를 생성하지 않는다. 실제 출력이 완료된 뒤 시작된 사용자 발화는 기존 LaptopVoice 연결에서 DIALOGUE로 이어진다.

기존 허락 방식은 `--visual-intent-permission` 옵션에 남아 있다. 기존 `--proactive`와 일반 콘솔의 도구/대화 경로를 유지했다. 고정 질문 사전 생성은 직접 모드에서 실행하지 않는다. Qwen3-VL-4B/NF4, 프레임 선택, GPU worker, 시각 판단 임계값은 변경하지 않았다.

## 정책과 설정

| 항목 | Low | Medium | High |
|---|---|---|---|
| 일반 최소 간격 | 1,800초 | 600초 | 300초 |
| Task 기준 | 중요도 4 이상 또는 기한 30분 이내 | 유효 Task·일정·후속 확인 | Medium과 동일 |
| Task 없는 대화 | 차단 | 차단 | 유효한 최근 관심사가 있을 때 |
| 무응답 뒤 간격 하한 | 600초 | 600초 | 600초 |
| 활동·DND·다중 인물·발화·관측 만료·미확인 장면 | 공통 차단 | 공통 차단 | 공통 차단 |

실제 간격은 일반 최소 간격, 무응답 및 이전 거절 보류 중 필요한 가장 긴 조건을 따른다. 현재 정책은 실증 최적값이 아닌 조정 가능한 초기값이다. High의 관심사 후보는 최근 7일·confidence 0.8–1.0·유효 기억만 허용한다. private/sensitive/blocked 자료를 직접 읽지 않는다. 동일 내용 후보의 전달 상태를 영속 보존하며 설정 변경이 이를 초기화하지 않는다. 일부 오디오가 출력된 뒤 재생 실패하면 UNKNOWN으로 남겨 같은 후보를 자동 반복하지 않는다.

설정은 사용자 키별 SQLite에 저장하고 콘솔에서 즉시 변경한다. 예약 시의 설정과 재생 시 적용 설정을 별도로 기록한다. High→Low/Off로 자격을 잃은 대기 음성은 최종 재생 전 차단한다. 자세한 명령과 로컬 Python 인터페이스는 [강도 가이드](proactive-companion.md)에 있다. 로컬 저장소에 원격 인증 기능이 있는 것은 아니다.

## 주요 수정 파일

| 파일 | 변경 |
|---|---|
| `proactive_v1/companion.py` | 사용자별 설정 저장·검증, 강도 정책, 최근 관심사 후보, 직접 예약·최종 승인·쿨다운 |
| `proactive_v1/companion_dialogue.py` | 같은 음성 연결의 후속 대화, 전사 중복/만료, 메모리 내 제한된 이력, 대화 중단 |
| `proactive_v1/agent.py` | 선택적 직접 정책, DIRECT/DIALOGUE 재생 승인, 부분 출력 불명 처리 |
| `proactive_v1/models.py`, `memory.py`, `storage.py` | 출력 종류 및 실제 기한/맥락 메타데이터, 기존 DB 후보 갱신, ACK 분리 |
| `proactive_v1/laptop_voice.py` | permission 없이도 명시적으로 예약된 직접·후속 오디오만 수신 |
| `proactive_v1/visual_intent_live.py` | 기본 직접 모드, 설정 콘솔 명령, 마지막 장치 gate, 후속 대화와 장치 종료 연결 |
| `proactive_v1/visual_intent_bridge.py` | 다른 보류 사유에 가려지지 않는 독립 DND 검사 |
| `proactive_v1/visual_intent_metrics.py` | DIRECT T0–T6와 지연 분포, 미발화 분모, 허락 질문과 분리 |
| `main.py` | 실험용 permission 옵션, Off 저장, 사용 명령 안내 |
| `proactive_v1/tests/test_companion.py`, `test_visual_intent_metrics.py`, `test_visual_intent_live.py` | 신규 계약/경합/안전·지표 회귀, 기존 허락 시험의 명시적 모드 선택 |
| `README.md`, `docs/visual-intent.md`, 본 가이드·보고서 | 변경 동작·실행·제한·검증 결과 |

기존 git status에는 이번 작업 이전의 변경이 다수 있다. 전체 git diff를 이번 기능의 변경 목록으로 간주하지 않았다. 작업 시작 시 기존 핵심 파일 해시를 로컬 runtime에 기록했다.

## 자동 검증

| 검증 | 결과 |
|---|---|
| 직접 정책·설정·후속 대화 신규 테스트 | **통과**: 25개 |
| 기존/신규 Visual Intent 지표 테스트 | **통과**: 9개 |
| 최종 앱 회귀, GUI 제외 | **통과**: 351 passed, 10 deselected, 160 subtests |
| GPU 실험 코드 전용 환경 | **통과**: 118 passed |
| 기존 아바타 전용 환경 | **통과**: 54 tests OK |
| CLI `main.py --help`, tracked diff 공백 검사 | **통과** |
| 전체 앱 회귀(후속 메타데이터 회귀 1개 추가 전) | **실패**: 358 passed, 2 failed, 160 subtests |

전체 앱 실패는 기존 `PipelineTests.test_gui_button_saves_current_question_and_disables_duplicate_submission`의 ASK 대신 IGNORE 결과와 `DashboardDataTests.test_gui_displays_live_values_selected_json_and_export`의 Tk 창 생성 불가다. 같은 작업의 다른 실행에서는 Tk 실패가 없거나 다른 GUI 시험에서 발생했다. 기존 날짜 의존 GUI 실패를 이번 변경으로 고쳤다고 주장하지 않는다. 최종 비GUI 회귀에서는 새로운 실패가 발견되지 않았다. lint/typecheck 도구를 별도로 실행했다는 주장은 하지 않는다.

Mock 기반 시험은 외부 API·유료 모델·실제 사용자 행동 시험이 아니다. 직접 출력 ACK, 한 번만 재생, 출력 실패/부분 재생 불명, 만료/무효 후보, 현재 강도 재확인, DND, VLM 활동 WAIT, 사용자 분리·설정 재시작 유지, 후속 전사 중복과 지연, 대화 도중 새 주제 차단을 확인했다. 독립 코드 리뷰의 DND·Off 경합·활성 대화·지표 혼합 문제를 수정하고 회귀를 추가했다.

## 실제 장치 점검

| 검증 | 결과 |
|---|---|
| 카메라·마이크 열기/수집/종료/재실행 | **통과**: 2회, 각 카메라 3프레임, 마이크 활성·표본 수신 확인 |
| 스피커 출력 장치 | **통과**: 0.2초 무음 PCM, DAC 콜백 1회, drain 완료 |
| 실제 한국어 직접 발화 청취 | **미검증**: 무음 장치 점검은 음성 청취 시험이 아님 |
| Qwen3-VL-4B 기존 GPU worker 로드/종료 | **통과**: NF4, 356개 Linear4bit 모듈, 로드 약 8.48초, worker 종료 |
| 종료 후 GPU 메모리 | **통과**: nvidia-smi 0 MiB |
| 새 직접 경로의 실제 Realtime 왕복·사람 응답 | **미검증** |
| 사람 행동에 따른 Low/Medium/High 개입 및 오개입률 | **미검증** |
| 장시간 반복 안정성 | **미검증** |

장치 점검에서 원본 영상·음성 파일을 저장하지 않았다. GPU 로드 시간은 VLM 추론 지연이 아니다. 이번 작업에서 모델 추론 최적화나 새로운 인식 모델/라이브러리 설치는 수행하지 않았다. 사용자가 추가 참여를 종료한 상태이므로 새 행동·음성 참여를 요청하지 않았다.

## 성능·완료 기준

DIRECT 전용 집계에 T0 마커, T1 캡처, T2 추론 시작, T3 판단, T4 승인, T5 DAC 시작, T6 drain을 보존한다. `decision_to_approval_s`, `approval_to_audio_s`, `audio_duration_s`와 전체 행동→음성 지연 분포를 제공한다. 허락 질문 승인과 사용자가 요청한 후속 대화를 직접 개입 지표에 섞지 않는다. 질문이 없는 종료된 휴식 마커도 분모에 남긴다. 수동 마커 오차와 DAC 추정의 한계를 유지한다.

새 방식의 실제 행동→음성 측정 표본이 없으므로 **5초 목표, 변경 전후 실제 지연 개선, 실제 오개입률은 미검증**이다. 허락 질문 제거만으로 기존 215초 문제나 추론 지연이 해결됐다고 보지 않는다. 이전 미세 움직임에 대한 반복 장면 보류와 음성 전사 누락 가능성도 남는다.

| 최종 요구사항 | 판정 |
|---|---|
| 허락 질문 제거·ASK를 직접 후보에 연결·가짜 YES 없음 | **통과**: 코드/자동 시험 |
| Task/Memory 근거, 세 강도 차이, Medium 기본 | **통과**: 코드/자동 시험 |
| 설정 조회·변경·재시작 유지·사용자 분리·Off | **통과**: 로컬 기능 |
| 서버/API/모바일 앱 | **미검증 / 이번 범위 제외**: 사용자 지시 |
| 기존 안전 검사·거절/무응답·중복·오래된 출력 차단 | **통과**: 자동 시험 범위 |
| 같은 Realtime 음성 연결의 후속 대화·출력 ACK | **통과**: Mock 계약 시험 / **미검증**: 실제 사용자 왕복 |
| 기존 기능 회귀 | **통과**: 비GUI / **실패**: 기존 GUI 및 Tk 환경 항목 |
| 실제 카메라·마이크·GPU 종료 | **통과**: 짧은 장치 점검 |
| 실제 사용 행동 판단·5초 음성 시작 | **미검증** |
| 문서·기존 실행 명령·데이터 보존 | **통과** |

## 실행

```powershell
cd D:\Mind\mindmate
.\venv\Scripts\python.exe main.py --visual-intent
```

`you >`에서 `/proactive settings`, `/proactive level low|medium|high`, `/proactive pause`, `/proactive on`을 사용한다. 종료는 `q`, 개입 비활성화를 저장하면서 장치도 닫으려면 `/proactive off`다. 명시적 시험 후보는 기존 `--visual-intent-test-task "통합 검증용 알림"` 옵션으로만 추가한다. 실제 동작에는 기존 API 인증·Memory 연결·GPU 환경이 필요하다.
