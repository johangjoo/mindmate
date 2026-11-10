# 직접 Proactive와 강도 설정

> 2026-10-29: 기본 V1/V2는 [공통 Task 알림](task-reminders.md)으로 전환했다.
> `future_tasks`만 자동 알림에 사용하고 중요도→알림 시각 순으로 선택하며, 모든 강도에서 최소 5분 간격을 적용한다.
> 설정/전달 이력은 기존 V1 사용자별 DB를 공유한다. 아래 강도별 후보 표와 별도 설정 DB는 기존 장기기억 adapter 경로의 설명이다.
> V2의 후속 음성 대화는 그대로 유지한다.

현재 설정 서버는 없으며 사용자 요청에 따라 서버·HTTP API·모바일 UI는 구현하지 않았다. 기존 `main.py --visual-intent`에 직접 발화와 로컬 강도 적용을 통합한다. 모델·프레임 선택·장면 임계값은 변경하지 않는다.

## 동작과 초기 정책

VLM의 `ASK_PERMISSION` → 최신 관측·안전 검사 → 현재 강도의 후보 선택 → `DIRECT` 예약 → Realtime 음성 생성 → 현재 설정/후보/안전 재검사 → DAC 시작 → drain 완료 ACK 순서다. 허락 질문과 YES 상태를 만들지 않는다. 기존 `--proactive`는 변경하지 않으며 `--visual-intent --visual-intent-permission`으로 기존 실험 방식을 선택할 수 있다.

| 강도 | 최소 간격 | 후보 | Task 없는 대화 |
|---|---:|---|---|
| Low | 1,800초 | 중요도 4–5 또는 실제 기한 30분 이내 | 금지 |
| Medium (기본) | 600초 | 유효 Task·일정·명시적 follow_up 기억 | 금지 |
| High | 300초 | Medium + 최근의 명시적 관심사 | 근거가 있을 때만 |

수치는 기존 300초 운영 쿨다운을 바탕으로 정한 보수적인 초기값이며 최적 빈도로 실증한 값이 아니다. `proactive_v1/companion.py`의 `LevelPolicy`/`LEVELS`에서 조정한다. 대답이 없으면 최소 600초를 적용하므로 High의 300초는 응답이 있었을 때만 가능하다. 전달된 동일 후보는 다시 읽지 않는다. 새 Task를 반드시 정시에 전달하는 알람 시스템은 아니다. Low에서도 안전 조건과 최소 간격을 우회하지 않는다.

모든 강도에서 같은 휴식/전환 VLM 근거와 사람 1명·최신 카메라/음성·사용자 비발화·DND·일반 대화 보류·장면 최신성 검사를 사용한다. High는 활동 판단을 휴식으로 바꾸지 않는다. 최근 관심사는 `memory_type=interest`, confidence 0.8 이상, created_at 7일 이내, 유효 상태·유효 기한, 240자 이하의 실제 내용만 사용한다. private/sensitive/blocked 범위는 직접 읽지 않는다. 시간이나 휴식 사실만으로 대화 내용을 만들지 않는다.

## 저장과 실행 중 변경

```text
/proactive settings
/proactive level low
/proactive level medium
/proactive level high
/proactive pause
/proactive on
/proactive off
```

Medium 기본, 활성 여부는 강도와 별도다. `pause`는 개입을 비활성화하고 장치를 유지한다. `on`은 활성화한다. `off`는 비활성화를 저장하고 기존 장치 종료 동작도 수행한다. `q`는 설정을 변경하지 않고 종료한다. 실제 설정은 Git 제외된 `proactive_v1/runtime/companion-settings.sqlite3`에 호스트의 DEFAULT_USER_ID로부터 얻은 사용자 키별로 저장한다. 테스트 주입은 테스트 저장소로 격리된다.

`Preferences(store, host_user_id).get()`과 `.update(proactive_enabled=bool, proactive_level='low'|'medium'|'high')`가 로컬 Python 인터페이스다. 결과에는 `revision`, `updated_at`이 있다. 잘못된 값은 거부한다. DB 읽기 실패 시 판단 루프는 오류를 기록하고 발화하지 않는다. 값은 매 판단/재생 직전 읽으므로 재시작이 필요 없다. 최초 예약 값과 실제 재생 승인 값은 각각 `companion_settings`/`applied_companion_settings`에 기록한다. High→Low/Off로 자격을 잃은 생성·대기 음성은 재생 직전에 실패 처리한다. 이미 시작한 소리를 강도 변경으로 되돌리지는 않는다.

설정 변경은 출력 기록·후보 dedup·이전 거절/미응답 보류를 지우지 않는다. 실패한 미재생 출력은 기존 재시도 간격 이후 최신 관측으로 재평가하고, 전달 여부 불명 출력은 같은 후보를 자동 재전송하지 않는다. 향후 서버를 붙일 때에는 **서버 인증에서 얻은 사용자 ID**에 이 저장소를 결합해야 한다. 이 로컬 인터페이스가 원격 인증/사용자 권한을 제공하는 것은 아니다.

## 음성 대화와 경계

직접 발화 완료 이후 60초 동안 시작된 사용자 음성을 기존 LaptopVoice 마이크·VAD·전사·WebSocket에서 받는다. 같은 연결에서 사용자 요청에 답하는 `DIALOGUE`를 생성한다. 원래 콘솔 Realtime 연결은 유지하며 새로운 세 번째 연결이나 마이크를 추가하지 않는다. 최대 8개 대화 메시지를 RAM에서 유지한다. 원본 음성과 사용자 전사는 새 기능의 로그/DB에 저장하지 않는다.

Realtime 응답은 `conversation: none`과 명시적 대화 입력을 사용하고 출력 큐를 공유한다. 응답 생성 완료와 스피커 완료를 구분한다. [공식 response.create 계약](https://developers.openai.com/api/reference/resources/realtime/client-events#response.create)을 따른다. 후속 답변은 사용자가 요청했으므로 새 VLM 휴식 판단을 요구하지 않지만 사람 수·센서 최신성·현재 발화·DND·일반 대화 출력 충돌은 확인한다.

후속 음성 경로의 도구는 비활성이다. 일정 생성 등 실제 외부 작업은 본 앱의 기존 확인 절차로 안내하며, 실행했다고 주장하지 않도록 지시한다. 작업 완료를 일반 “네”로 처리하거나 Memory를 임의로 갱신하지 않는다. 출력 중 마이크 에코 차단은 기존 동작을 유지하므로 음성 barge-in은 제공하지 않는다. 답변이 없으면 같은 질문을 재생하지 않으며, “그만”, “지금 말하지 마”, “나중에” 등 명시적 중단은 대화 창을 닫는다.

## 성능과 재현

`/intent scenario <이름>` → 실제 행동 → `/intent mark TAKING_BREAK` → 휴식 → 직접 발화 → 음성 응답 → `/intent end` → `q`로 기록한다. 마커 입력과 실제 동작의 오차를 기록해야 한다. `python -m proactive_v2.visual_intent_metrics <실행 폴더>`의 `direct_speech`에서 T0–T6, 실제 시작 분포와 미발화 사례를 확인한다. 최상위의 이전 허락 질문 수치와 섞지 않는다. DAC는 장치 API 추정이며 사람이 들은 시각의 직접 측정이 아니다.

새 직접 발화의 실제 사용자 행동/음성 성공률과 5초 목표는 미검증이다. 이전 허락 질문의 성공 기록을 새 기능 검증으로 재사용하지 않는다. 자동 테스트와 최종 실행 결과는 [검증 보고서](companion-validation.md)를 참고한다.
