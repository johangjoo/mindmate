# Visual Intent 실험 경로

> 현재 운영 구조·설정·한계는 [공개 V1 문서](../docs/visual-intent.md)를 기준으로 한다. 아래는 기존 실험 API/데모 기록이며 루트의 개인 시험 보고서는 로컬 보존·공개 제외다.

이 경로는 기본 비활성이다. 새 C 형식은 과거 근거를 보존하지만 의도 범주와 시각적 세부 오류가 남아 운영 기본값으로 채택하지 않았다. 연구 결과는 프로젝트 루트의 `VLM_INTENT_FINAL_REPORT.md`에 있다.

실제 본 앱 연결은 이제 `venv/Scripts/python.exe main.py --visual-intent`로 명시적으로 선택할 수 있다. 기존 `--proactive` 경로는 그대로다. 실제 장치 점검 결과, 실행 옵션, 참여자 테스트 절차는 프로젝트 루트의 `VISUAL_INTENT_LIVE_TEST.md`를 따른다. 아래 모듈/격리 demo 설명은 그대로 사용할 수 있다.

## 바로 재현

프로젝트 루트 PowerShell에서 실행한다. 출력 디렉터리는 매번 새 이름을 사용한다. 로컬 체크포인트와 기존 실험 venv만 사용하며 모델을 다운로드하지 않는다.

```powershell
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:TEMP='D:/Mind/mindmate/experiments/activity_recognition/.tmp'
$env:TMP=$env:TEMP
$python='experiments/activity_recognition/.venv/Scripts/python.exe'
& $python -m experiments.activity_recognition.vlm_ab.intent_demo --simulate --output experiments/activity_recognition/runs/intent_demo_replay
& $python -m experiments.activity_recognition.vlm_ab.intent_study --output experiments/activity_recognition/runs/intent_compare_replay --repeats 3
```

`intent_demo`는 별도 GPU worker에서 실제 3장 이미지 추론을 수행한다. 기존 Agent의 Task 조회·허락 질문·YES/NO·재생 ACK·SQLite 경로를 실행한다. 센서, Task 저장소 응답, 사용자 답변, 연결 상태, 스피커 ACK, 호스트 시각은 합성이다. 실제 마이크/카메라/스피커나 외부 장기기억 서버를 열지 않는다.

## 모듈 계약

`VisualIntentEstimator(backend).estimate(frames)`는 모델을 한 번만 호출한다. 각 frame은 `_path`, `timestamp`, `sha256`을 포함한다. timestamp는 초이며 세 프레임은 T−10/T−5/T, 허용 오차 0.25초이다. 모델 고정값은 Qwen3-VL-4B NF4, max_pixels=262144, greedy, max_new_tokens=640이다. 마지막 값은 실제 생성 길이가 아니다.

출력은 `raw`, `prediction`, `observations`, `intent_is_hypothesis`, `error`, `issues`, 시간·토큰·GPU 통계를 포함한다. `prediction`은 `{past,now,intent,decision,reason}`이다. 엄격한 스키마 실패 시 prediction은 null이다. 원문을 WAIT/ASK로 교정하지 않는다. 길이/의미 검토 표식은 별도로 보존한다. 이 검사는 환각을 완전히 탐지하지 못한다.

## 선택적 호스트 연결 API

`select_visual_intent_bridge(IntentBridgeSettings.from_json(...), session=..., memory=..., output=..., store=..., clock=...)`는 `route=legacy`이면 None, 실험 route이면 bridge를 반환한다. None이면 호스트가 기존 서비스를 유지한다. 설정의 enabled는 false이며 본 앱에서는 명시적 `--visual-intent`가 활성화를 선택한다. `VisualIntentLiveService`가 아래 연결 책임을 구현한다.

실험 호스트의 연결 순서는 다음과 같다.

1. 기존 `RemoteMemoryAdapter`, `RealtimeOutputAdapter`, `SQLiteStore`, clock/session을 주입한다. 실제 서버/TTS 연결은 이번 시험 범위 밖이다.
2. 기존 카메라 callback의 BGR 배열을 `B10FrameBuffer.publish(image,captured_at,valid=...)`에 전달한다. 새 카메라를 열지 않는다. 현재 버퍼는 0.2초 이상 간격으로 최대 64장과 관찰 창의 시간 범위를 지키며 잘못된 입력이면 비운다. `latest(now)`가 세 장을 준비할 때까지 추론하지 않는다.
3. 기존 공유 카메라·오디오에서 만든 `SensorSnapshot`을 `bridge.ingest()`로 전달한다. 마이크를 추가로 열지 않는다. 현재 인물·발화·소리의 신선도를 검사한다.
4. `VisualIntentProcess`를 시작하고 `VisualIntentCoordinator(worker,bridge).analyze_async(frames)`로 호출한다. 모델 로딩은 `await asyncio.to_thread(worker.start)`로 event loop 밖에서 수행한다. 실시간 입력에는 실제 UTC 캡처 epoch를 사용한다. 보관 영상의 상대 초를 현재 epoch처럼 사용하면 안 된다.
5. `await bridge.agent.tick_async()`를 사용한다. 기존 Agent가 유효한 미완료 Task와 중복/재시도 정책을 검사한다. 신규 경로에는 RestEvidencePredictor의 4-of-5 투표를 추가하지 않는다.
6. 발화 직전에 `agent.prepare_playback(output_id)`를 검사하고 실제 재생 완료 후에만 `confirm_delivery(output_id,delivered=True)`를 전달한다. ACCEPTED는 전달 완료가 아니다. YES/NO는 `handle_permission`으로 전달한다. 연결 끊김·일반 대화·DND·오래된 관측은 발화를 보류한다.
7. 일반 대화 시작/사용자 발화 시 `bridge.note_user_activity()`를 호출한다. 종료 시 `bridge.closed=True`, `await asyncio.to_thread(worker.close)` 후 store를 닫는다.

추론/프로토콜 실패는 coordinator가 이전 ASK를 폐기하고 model_ready=False로 기록한다. bounded reader/writer 및 timeout/close는 기존 VLMProcess를 재사용한다. model 설정을 연구 설정과 다르게 넘기면 조용히 무시하지 않고 오류를 낸다.

SQLite `visual_intent_observations`에 원문·가설·검토 표식·시점·적용 여부가 기록된다. 실험 bridge가 일관성 문제로 발화를 보류해도 VLM의 원래 ASK는 그대로 남으며 WAIT 정답으로 집계하지 않는다. 현재 CONTINUING/RESUMING/UNKNOWN+ASK는 보수적으로 검토 보류한다. 활동 중 수용 가능한 실제 사례의 정답 검증 전 임시 제약이다.

## 사람이 확인해야 하는 항목

기존 촬영 도구를 재사용하고 다음으로 모델 출력이 없는 검토 양식을 만든다.

```powershell
& $python -m experiments.activity_recognition.vlm_ab.intent_review experiments/activity_recognition/data/multiframe_T25_20261027/dataset.json --output experiments/activity_recognition/runs/intent_review_new.json
```

양식은 각 시점의 실제 이미지와 빈 관찰/의도/수용성 필드를 포함한다. null은 미검토이며 정답이 아니다. 예전 endpoint의 참가자 라벨을 T25에 복사하지 않는다. 과거와 현재 관찰 사실은 관찰자가, 실제 의도와 허락 질문 수용성은 해당 참가자가 따로 확인해야 한다.
