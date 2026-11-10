# V2 Visual Intent: 현재 동작과 한계

GPU PC와 실제 기기를 분리해 상시 실행하는 명령·설정은 [기기 실행 안내](../proactive_v2/DEVICE.md)를 참고한다.

## 입력에서 실제 발화까지

카메라 수집과 GPU 추론은 독립적으로 진행한다. 기본 10초 창에서 T−10/T−5/T 세 장을 선택하고 Qwen3-VL-4B-Instruct를 NF4로 한 번 호출한다.
2026-11-08부터 기본 `focus_aware` 정책은 활동 전환과 별도로 집중 근거를 판단하며 출력은 6필드다.

```json
{"past":"browsing phone","now":"casually scrolling phone","intent":"CONTINUING_ACTIVITY","attention":"CASUAL","decision":"ASK_PERMISSION","reason":"casual leisure without focused work"}
```

예시는 스키마 설명이며 특정 영상의 정답이 아니다. past/now는 관측, intent는 가설, decision은 모델 제안이다. 실제 발화는 Task·사람 존재·발화·대화·DND·쿨다운·중복·만료·장면 최신성 검사 뒤 결정된다.

목표는 확실한 휴식만 찾는 것이 아니라 **지속적인 집중을 방해할 가능성이 큰 순간을 피하는 것**이다.

| attention | 의미와 정책 |
|---|---|
| FOCUSED | 지속적인 타이핑·필기·공부·정밀 작업 등의 강한 관여 근거. WAIT. 모델이 ASK를 함께 내도 실제 발화는 보류 |
| CASUAL | 가벼운 휴대폰 사용·TV 시청·걷기·정리·휴식 등의 근거. 활동이 계속되거나 다시 시작돼도 ASK 허용 |
| UNKNOWN | 활동 판단 근거 부족. 이번 관측은 보류하고 이후 영상을 다시 판단. 시간이 지났다는 이유로 ASK를 강제하지 않음 |

휴대폰 보유·시선 고정·정지·움직임 자체를 강한 집중으로 단정하지 않는다.
CASUAL에는 빈손·기댄 자세·확실한 작업 종료를 요구하지 않는다. 손이 가려져도 가벼운 활동이
식별되면 판단할 수 있지만, 얼굴만 보이고 활동을 알 수 없다면 UNKNOWN이다.
attention은 실제 정신 상태의 정답이 아닌 시각적 가설이다. 프롬프트와 스키마 검사는
환각이나 미세한 작업 재개를 완전히 탐지하지 못한다. 새 FOCUSED/WAIT가 도착하면 대기 음성을 재검사한다.

## 현재 설정

`proactive_v2/visual_intent_settings.json`은 기본 10초 uniform, 262144 pixels, max_new_tokens 160이다. `frame_sampling=recent`는 T−window/T−1/T이며 5/10초 창을 선택할 수 있지만 기본값은 아니다. 실제 timestamp 오차 ±0.25초와 최신 프레임 나이를 검사한다.

버퍼는 0.2초 이상 간격, 최대 64장으로 제한하고 관찰 창 밖 프레임을 제거한다. 실제 입력은 세 장이다. GPU 요청은 한 번에 하나이며 추론 뒤 3초 고정 대기는 없다. 최신 유효 ASK는 Agent를 즉시 깨운다.

장면 차이는 의미 판단이 아닌 최신성 검사다. 기본 focus_aware의 평균 픽셀 차이 임계값은
`focus_scene_change_threshold=0.08`, 기존 rest_only는 `scene_change_threshold=0.04`다.
이 초기값은 작은 자세·화면 변화를 덜 차단하기 위한 조정이며 실제 영상에서 최적화된 값은 아니다.
큰 변화, 잘못된 프레임, 10초를 넘긴 관측은 계속 보류한다. 미세한 작업 재개는 이 검사만으로
알 수 없고 다음 VLM 판단을 기다릴 수 있다. 크게 움직이는 장면은 여전히 반복 보류될 수 있다.

기존 휴식 전용 판단으로 돌아가려면 설정 JSON의 `decision_policy`를 `rest_only`로 바꾸고
재시작한다. `--visual-intent-permission`은 설정과 무관하게 rest_only를 사용한다.
기존 연구 도구의 VisualIntentEstimator/VisualIntentProcess 기본값도 rest_only이며,
실사용 서비스가 focus_aware를 명시적으로 전달한다. 예전 5필드 결과는 기존 검사로 읽되
focus_aware GPU worker가 attention을 빠뜨린 새 출력은 오류로 보류한다.

## 음성과 검증 상태

휴대폰/TV 시청 중에도 항상 말한다는 뜻은 아니다. 알릴 Task, 한 사람 재실, 비발화,
소음·DND·최신성·5분 간격 조건을 만족해야 한다. 현재 마이크 VAD는 TV 음성과 사용자 음성을
확실히 분리하지 못하므로 TV 소리가 말소리로 잡히면 보류될 수 있다. 음성 안전 검사는 해제하지 않았다.
새 attention 정책의 실제 방 안 오개입률과 장시간 안정성은 아직 검증되지 않았다.

기본 실행은 허락 질문 없이 `DIRECT` 출력을 생성한다. VLM의 ASK를 개입 기회로 해석하며, V1과 같은 `future_tasks` 알림 시각·전달 정책을 사용한다. V2의 후보 순서는 내용 중요도 대신 현재 시간 긴급도로 정한다. 현재 정책과 안전 조건을 예약 및 재생 직전에 다시 확인한다. `output_id`, DAC 추정, 완료 ACK를 유지하며 permission probe/가짜 YES는 만들지 않는다. 사용자 후속 응답은 같은 음성 연결에서 `DIALOGUE`로 처리한다. [공통 Task 정책](task-reminders.md)을 참고한다.

2026-10-29 공개 사진과 보관 영상을 이용해 실제 GPU·Realtime 음성·스피커를 추가 확인했다.
소파 휴식 사진에서 직접 알림 DELIVERED를 기록했으며, 연속 영상에서는 CPU 스레드 제한으로
지연이 줄어든 사례와 첫 추론/장면 변경 보류를 함께 확인했다. [시험 조건과 결과](replay-validation.md)를 참고한다.

`--visual-intent-permission` 실험 옵션에서만 고정 질문을 RAM에 사전 준비하며 기존 YES/NO·재확인 경로를 사용한다. 아래 단락은 **이전 허락 질문 방식의 결과**이며 위 직접 발화 검증과 별개다.

실제 카메라·GPU·스피커 연결과 질문 재생은 확인했다. 기존 긴 지연에는 장면 차단, 모델 WAIT, 유효 ASK의 다음 tick 전 만료가 겹쳤다. 프레임 저장 간격과 선택 오차가 맞지 않아 분석 시작이 정체되는 문제도 재현·수정했다.

동일 보관 영상에서 출력 축약은 추론 시간을 줄였지만 실시간 성능 보장은 아니다. **5초 내 발화, 자연스러운 움직임 반복 차단 해소, 안정적인 음성 YES→본 알림은 완료되지 않았다.** 최신 실제 시험에서는 질문은 들렸지만 보고된 YES가 접수되지 않아 본 알림이 없었다. 추가 마이크 점검은 참가자 요청에 따라 진행하지 않았다.

얼굴 검출 없이 몸 검출만으로 질문 가능은 확인했지만 시선을 포함한 행동별 정확도·오개입률·장시간 안정성에는 충분한 반복과 정답 라벨이 없다. 자동 회귀/보관 영상/참가자 검증을 혼합해 성공률을 만들지 않는다. 개인 시험 시각·원본 프레임·DB와 상세 보고서는 공개 제외다.

## 재현 시 기록

기존 휴식 마커 기반 지연 통계는 가벼운 활동 중의 개입 기회를 모두 포함하지 않는다.
focus_aware 평가는 `attention`, `decision_policy`, 사용자 `expected_decision`을 함께 확인한다.
활동 중이라는 이유만으로 오개입을 판정하지 않으며, 사용자 WAIT 라벨과 실제 음성을 연결한다.

모델 준비 뒤 행동을 시작한다. MindMate의 `/intent scenario <이름>`, `/intent mark TAKING_BREAK`로 구간/전환 시각을 남긴다. `/intent label`은 사람이 확인한 analysis_id의 정답을 별도로 기록한다. 모델 출력은 정답이 아니다.

T0 사람 마커, T1 캡처, T2 추론 시작, T3 판단 완료, T4 재생 승인, T5 DAC 시작, T6 출력 drain 완료를 분리한다. 수동 마커의 동작 오차가 있을 수 있고 DAC는 사람이 들은 시각의 직접 음향 측정이 아니다. 발화 없는 종료된 휴식 마커도 지연 성공률 분모에 포함한다. 집계의 기존 최상위 지표는 PERMISSION이며 `direct_speech`는 DIRECT만 집계한다. 사용자 요청의 DIALOGUE를 선제 개입 성능에 섞지 않는다.
