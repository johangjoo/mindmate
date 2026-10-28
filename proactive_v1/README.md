# 공용 Proactive Agent와 기존 허용 질문 경로

현재 제품 버전 V1은 [단일 프레임 규칙 알림](../docs/proactive-v1.md), V2는 [Visual Intent](../docs/visual-intent.md)입니다. 이 폴더명은 기존 import 호환성을 위해 유지합니다. 아래는 공용 Agent의 기존 허락 질문/개인화 실험 경로 설명입니다.

문서 기준: 2026-10-25 현재 저장소 코드와 제공 설정. 다른 앱과의 관계는 [상위 README](../README.md)를 참고하세요.

장기기억에서 알림 후보를 찾고, 카메라·마이크의 현재 상황을 판단한 뒤 **질문 → 사용자 YES/NO → 본 알림** 순서로 실행합니다. 운영·데모·테스트 모두 `ProactiveAgent` 하나를 사용합니다. V1/V2의 직접 알림은 별도 서비스가 이 Agent에 정책을 연결해 사용합니다.

제공된 `settings.json`은 상체 문맥을 켜므로 **Feature 4.0 / 파이프라인 로그 3.0**을 사용합니다. 기본 노트북 sensor profile은 `laptop-pose-v4`입니다. 몸·사물·자세·환경음, 상체 6관절 움직임과 안정된 상태 전환을 관찰하고, 질문 시점·알림 시점·알림 도움 여부를 각각 평가합니다. 계산식과 플랫폼 제한은 **[멀티모달 수집 설명](docs/multimodal.md)**을 참고하세요. 이전 스키마와 DB는 보존하며 개인화에서는 다른 스키마·장치 profile을 섞지 않습니다.

`proactive.app.hardware`의 공유 하드웨어 어댑터를 재사용합니다. 아바타와 독립 센서 앱은 제거했습니다.

## 구조와 실행 환경

```text
proactive_v1/
├── __main__.py, runtime.py # 모듈 진입점과 JSONL/호스트 연결
├── agent.py               # 공통 판단·질문·알림 파이프라인
├── memory.py, storage.py   # 기억 후보와 SQLite 큐·로그·평가
├── context.py, features.py, predictor.py # 이력·특징·규칙
├── permission.py, output.py # 질문 응답과 실제 전달 확인
├── laptop.py, laptop_sensors.py, laptop_voice.py # 장치·음성 실행
├── perception.py, semantic.py, pose_context.py # 화면·모델·상체 문맥
├── dashboard.py, dashboard_data.py, tuning_panel.py # 조회·평가·개인화 UI
├── calibration.py, personalization.py # 검증·정책 적용·복원
├── clock.py, models.py, config.py # 시계·데이터·설정
├── demo.py, run_laptop.ps1 # 합성 데모와 노트북 런처
├── settings.json, laptop_settings.json
├── setup_models.py, model_manifest.json
├── requirements-laptop.txt, requirements-perception.txt
├── runtime/               # 로컬 DB, models/, deps/, exports/
├── tests/
└── docs/
```

아래 실행 명령은 별도 표시가 없으면 상위 `D:\Mind\mindmate` 기준입니다. `run_laptop.ps1`은 `venv/Scripts/python.exe`를 선택하고 이 작업 위치로 이동합니다. 기본 JSONL 명령은 장치를 직접 열지 않지만 원격 기억을 조회할 수 있습니다. 외부 연결 없이 확인하려면 `--demo`를 사용하세요.

## YES/NO 기반 개인화 사용법

화면의 **0.5초 갱신**은 답변 제한 시간이 아닙니다. 질문이 실제 재생 완료된 뒤 15초 안에 답변을 시작해야 합니다. 제때 감지한 발화의 전사가 늦으면 최대 15초만 추가로 기다립니다. 수집 모드에서는 무응답 이후 재질문 대기도 저장한 수집 간격을 사용합니다. 발화/움직임/센서 조건 때문에 더 늦어질 수 있습니다.

실시간 화면의 **YES · 지금 괜찮아요 / NO · 지금은 어려워요** 버튼으로도 답할 수 있습니다. 질문 재생 완료 후 원래 15초 기한 동안만 활성화되며 버튼/음성 중 먼저 확정된 응답만 저장합니다. 응답 방식은 `permission_response_method=BUTTON/VOICE/TEXT`, 레이블 출처는 `USER`로 따로 기록됩니다. 저장 기록만 보는 화면에서는 버튼이 비활성입니다.

수집 모드는 **운영 예측이 NO여도** 다양한 움직임/활동에서 연구 질문을 할 수 있습니다. 현재 발화·큰 소리·부재·필수 관측 부족은 차단합니다. 원래 규칙 예측과 `sampling_prediction`을 분리해 저장하며, 실제 알림은 사용자 YES 이후에만 전달합니다. 개인화 화면에서 작은/중간/큰 움직임 구간별 YES/NO와 버튼/음성 응답 개수를 확인하세요. 움직임은 집중도 자체가 아닙니다.

최근 질문 상태에는 응답 대기·전사 대기·YES/NO 판독 불가·인식 실패·시간 초과와 인식한 문장이 표시됩니다. 일반 WAIT/IGNORE 기록은 사용자 미응답이 아니라 **질문 아님**입니다. “네, 괜찮아요.” 같은 전사도 지원하지만 “뭐?” 또는 모호한 답변은 임의로 YES/NO를 붙이지 않습니다.

전체 구조, 사용한 모델/기술의 근거, 수정할 코드 위치는 **[개인화와 코드 구조 설명](docs/personalization.md)**을 먼저 읽으세요.

1. 기존 실행을 종료하고 아래 실행 예시로 새 버전을 실행합니다.
2. 화면 오른쪽 위 **YES/NO 개인화 · 수집 설정**을 누릅니다.
3. **수집 모드 켜기 → 질문 최소 간격 60초 → 수집 설정 저장**. 범위는 30~3600초이며 수집 중 질문 cooldown, 거절 후 대기, 응답 시간/허용 기한 만료 후 대기는 이 간격을 따릅니다. 본 알림 전달 실패는 별도로 `unanswered_retry_seconds`를 사용합니다.
4. 반복 연구는 **연속 연구 수집**을 켜고 저장합니다. 후보가 없을 때 새 시험 후보를 생성합니다. 실제 기억에는 쓰지 않습니다. 체크하지 않으면 **수집용 시험 후보 1개 추가**로 한 번씩 시험합니다.
5. **최적값 찾기 · 검증** 또는 여섯 값을 골라 **선택 값 검증**을 누릅니다. 움직임 하한도 조정 가능하며 상한보다 작아야 합니다.
6. 검증을 통과하면 **검증 결과 적용**이 활성화됩니다. 이전 버전을 선택해 **선택한 버전 복원**도 가능합니다.

```powershell
cd D:\Mind\mindmate
.\proactive_v1\run_laptop.ps1 --preview --trial-reminder
# 기존 기록으로 검증/설정만 관리. 장치나 API를 사용하지 않습니다.
.\venv\Scripts\python.exe -m proactive_v1 --dashboard --db runtime/laptop-trial.sqlite3
```

적용/복원은 다음 Agent 판단부터 반영되고, 이미 생성 중인 이전 정책의 질문은 재생 전 취소됩니다.
저장 화면에서 설정을 바꿔도 Agent가 실행 중이지 않으면 실제 질문은 하지 않습니다.
기존 구버전 프로세스는 재시작해야 합니다. 화면에 **저장 정책 버전 / 최근 Agent 반영 버전**을 표시합니다.

최소 유효 질문 40개, 3일 이상, 학습/검증 각각 YES와 NO 5개 이상을 요구합니다.
이 숫자는 적용을 시작하기 위한 하한이며 성능 보장은 아닙니다. 예측 YES와 사용자 YES를 혼동하지 않습니다.
데이터가 부족하면 이유를 표시하고 적용을 막습니다. 과거 로그를 수정하거나 무응답을 NO로 채우지 않습니다.
정책과 검증 결과는 현재 DB의 `policy_versions`, `calibration_reports`에 저장하며 `settings.json`은 덮어쓰지 않습니다.

## 실행

```powershell
cd D:\Mind\mindmate
python -m proactive_v1 --demo
```

첫 명령은 합성 입력과 가상 시간으로 다음 흐름을 보여줍니다. 실제 장치나 유료 API는 호출하지 않습니다.

```text
WAIT → ASK_PERMISSION → NO → WAIT → ASK_PERMISSION → YES → INTERVENE → IGNORE
```

`--demo`의 기본 DB는 메모리 SQLite입니다. 합성 NO/YES는 실제 사용자 평가 데이터가 아닙니다.
사람이 읽기 편한 출력은 `python -m proactive_v1.demo`로도 볼 수 있으며 같은 Agent를 사용합니다.

## 노트북에서 실제 실행

실행 스크립트는 루트의 기존 `venv`를 사용합니다. `proactive_v1/runtime/deps`가 있으면 장치 의존성 검색 경로에 우선 추가합니다. 환경·모델이 준비되어 있는지 확인하고 아래 실장치 명령을 사용하세요.

## 실시간 화면과 저장 기록 보기

기존 `--preview`는 이제 카메라뿐 아니라 VAD/RMS/판단/저장 기록을 함께 보여줍니다.

```powershell
cd D:\Mind\mindmate
# 실제 장치 + 판단 + 음성 질문/응답 + 화면. 시험 기억은 명시적으로 선택합니다.
.\proactive_v1\run_laptop.ps1 --preview --trial-reminder
# 이미 저장된 시험 DB만 보기. 장치/Realtime/기억 서버를 호출하지 않습니다.
.\venv\Scripts\python.exe -m proactive_v1 --dashboard --db runtime/laptop-trial.sqlite3
```

상단에는 현재 VAD, RMS, dBFS, 큰 소리 여부, 최근 각각의 비율, 지속 시간, RMS 그래프와 차단선을 표시합니다.
규칙 YES/NO/UNKNOWN과 이유, 저장된 최종 행동/이유를 구분합니다. 사용자 YES/NO는 기록 목록의 별도 열입니다.
실시간 모드의 관측은 약 0.5초마다 갱신합니다. 저장 전용 모드는 **저장된 마지막 판단 시각**을 표시하고 카메라를 열지 않습니다.
카메라가 끊기면 이전 얼굴 이미지를 지우고 최신 프레임 없음으로 표시합니다. 데이터가 없으면 UNKNOWN입니다.

하단 목록에서 기록을 클릭하면 실제 저장 JSON을 볼 수 있습니다. 전체/허용 질문/YES·NO 응답 있음/특징 2.0/몸·움직임 3.0/상체·전환 4.0 필터가 있습니다. **선택 기록 평가**에서는 질문 타이밍 또는 알림 타이밍·도움 여부를 별도로 저장합니다.
한 번에 최대 200개를 표시하고, '이전 기록'으로 과거 자료를 봅니다. 희소 필터는 제한된 구간씩 검색하므로 빈 페이지에서
'이전 기록'이 활성화되어 있으면 더 오래된 구간을 계속 볼 수 있습니다. 상단 최신 번호는 전체 행 개수와 다를 수 있으며
YES/NO 개수는 **현재 페이지**의 값입니다. 이전 스키마1.0 음성값은 '구버전 혼합값'으로 표시합니다.

기록 조회/내보내기는 DB를 읽기 전용으로 열고 별도 worker에서 처리합니다. 개인화 창만 정책/보고서 저장용 연결을 사용합니다. 실행 중인 파이프라인과 같은 DB를 볼 수 있습니다.
큰 전체 JSON 조회를 매 갱신마다 수행하지 않으며, 파일 내보내기는 온라인 backup 복사본에서 수행해 느린 파일 쓰기가
실시간 SQLite commit을 오래 막지 않도록 했습니다. 화면을 열 때 API 호출이나 기존 기록 수정은 하지 않습니다.

### JSON이 저장되는 곳

**자동 판단 기록은 .json 파일이 아니라 SQLite의 `decisions.payload` 안에 JSON으로 저장됩니다.**
일반 실행은 `runtime/agent.sqlite3`, 시험 실행은 `runtime/laptop-trial.sqlite3`입니다.
독립 파일은 화면의 저장 버튼을 누르면 생성됩니다.

| 버튼 | 파일과 내용 |
| --- | --- |
| 전체 JSON 저장 | `proactive_v1/runtime/exports/<DB이름>_all_json_<시각>_<번호>.json` · 전체 판단 JSON 배열 |
| YES/NO JSONL 저장 | 같은 폴더의 `<DB이름>_permission_jsonl_<시각>_<번호>.jsonl` · 응답이 있는 질문을 한 줄에 한 JSON으로 저장 |

화면 맨 아래에 SQLite 경로, 내보내기 폴더, 저장 완료한 파일의 **전체 경로**를 표시합니다.
버튼은 현재 보고 있는 200개만이 아니라 해당 DB의 전체 자료를 대상으로 내보냅니다.
기존 파일을 덮어쓰지 않고 새 파일을 만들며, 미평가 레이블을 예측값으로 채우지 않습니다.
설정 JSON인 `settings.json`/`laptop_settings.json`은 판단 데이터 파일과 별개입니다.
신규 GUI 코드는 `dashboard.py`, 읽기/내보내기 코드는 `dashboard_data.py`에 있습니다.

현재 실행 중인 이전 Agent는 먼저 종료 후 재실행해야 새 독립 음성 특징/화면이 적용됩니다.

## 실장치 연결 명령

```powershell
cd D:\Mind\mindmate
.\proactive_v1\run_laptop.ps1 --preview
```

카메라·마이크·스피커를 실제로 열고, 기존 `.env`의 Realtime 모델/키와 원격 기억 설정을 읽습니다.
카메라 창의 초록 사각형이 얼굴 관측입니다. 처음에는 약 30초간 관측해야 최근 음성 비율을 계산할 수 있습니다.
조건이 맞고 알림 후보가 있을 때 질문을 음성으로 재생합니다. 질문이 끝나면 **“네” 또는 “아니요”**라고 짧게 답하세요.
YES이면 최신 상황을 다시 확인한 뒤 본 알림을 재생하고, NO이면 대기합니다. 창을 닫거나 Ctrl+C로 종료합니다.

직접 Python으로 실행하려면 `.\venv\Scripts\python.exe -m proactive_v1 --live --preview`를 사용합니다.
일반 `python -m proactive_v1`는 계속 JSONL 호스트 모드이며, `--live`를 붙여야 장치를 엽니다.
운영 DB는 `proactive_v1/runtime/agent.sqlite3`입니다. 이전 실행 기록을 삭제하지 않습니다.

실제 기억에 알림 후보가 없어도 장치 흐름을 확인하려면 명시적으로 시험 기억을 선택합니다.

```powershell
.\proactive_v1\run_laptop.ps1 --preview --trial-reminder
# 아래 명령은 클라우드 전송 없이 실제 입력과 출력 장치만 검사합니다.
.\proactive_v1\run_laptop.ps1 --check-devices
.\proactive_v1\run_laptop.ps1 --check-speaker
.\proactive_v1\run_laptop.ps1 --devices
```

시험 기억은 `MockMemoryAdapter`이며 실제 기억 서버에 추가하지 않습니다.
별도 `runtime/laptop-trial.sqlite3`를 사용하고, 이미 본 알림을 전달한 시험은 같은 DB에서 반복하지 않습니다.
새 실험을 할 때에는 `--db runtime/다른-시험이름.sqlite3`로 기존 자료를 보존합니다.
`--duration 60`은 60초 후 종료하며, 별도 지정이 없으면 계속 실행합니다.

이전 노트북 진단에서는 원격 기억 조회 TimeoutError가 기록되었습니다. 현재 서버 상태를 의미하지 않으며, 2026-10-25 문서 갱신에서는 서버를 재조회하지 않았습니다.
일반 운영 모드에서 서버가 응답하지 않고 저장된 후보도 없으면 장치 관측만 계속하며 임의의 질문을 만들지 않습니다. 명시적으로 켠 연속 연구 수집은 별도 시험 후보를 만들 수 있습니다.
원격 기억 서버와 분리해 장치 흐름을 시험하려면 위의 `--trial-reminder`를 사용하세요. 이 모드도 실제 음성에는 OpenAI Realtime을 사용합니다.
시험 DB에서 받은 응답과 특징을 꺼내려면 다음 명령을 사용합니다.

```powershell
.\venv\Scripts\python.exe -m proactive_v1 --db runtime/laptop-trial.sqlite3 --export runtime/laptop-training.jsonl --target permission
```

실제로 받은 YES/NO만 내보내며 미응답을 NO로 만들지 않습니다.

**음성 처리:** 마이크 PCM을 OpenAI Realtime에 보내 서버 VAD와 한국어 전사를 받습니다. 기존 계정의 API 사용량이 발생합니다.
카메라 영상은 로컬에서만 분석합니다. 영상/녹음 원본 파일은 저장하지 않으며, 허용 응답의 전사 문장과 레이블은 SQLite에 저장합니다.
`settings.json`의 `record_response_text=false`로 바꾸면 허용 응답 원문 대신 레이블/시각/이유만 기록합니다.
음성 생성과 실제 스피커 재생은 구분하며, 스피커 버퍼가 끝나야 전달 성공으로 기록합니다.
재생 중 입력과 재생 종료 이후에도 늦게 도착한 과거 오디오는 억제합니다. 네트워크가 끊기면 종료하며, 장치 정보가 없으면 UNKNOWN입니다.

### 판단을 쉽게 이해하기

1. 기억에서 **말할 이유**를 찾습니다. 명확한 일정/미완료/후속 확인이 없으면 질문하지 않습니다.
2. 몸·몸통 관절·얼굴 중 사람 존재 근거를 찾습니다. 모두 미검출이면 **UNKNOWN**입니다. 사용자 신원/집중/감정은 추측하지 않습니다.
3. 마이크에서 현재 음성이 있거나 소리가 큰 경우 개입을 막습니다. 큰 소리를 모두 말소리로 확정하는 것은 아닙니다.
4. 정상 관측한 최근 60초에서 VAD 비율과 큰 소리 비율을 따로 계산합니다. 기본은 각 30초 이상 관측, VAD 비활성/작은 소리가 20초 이상 연속, 최근 VAD 비율과 큰 소리 비율이 각각 10% 이하일 때 **YES 후보**입니다.
5. YES는 “좋은 시점일 가능성이 있다”는 규칙 예측입니다. 실제로 질문한 뒤 사용자의 YES/NO를 **별도 정답 후보 레이블**로 저장합니다.
6. YES 응답 뒤에는 사람이 보이고 현재 음성이 끝났으며 후보/데이터가 유효한지 다시 검사합니다. 본 알림을 재생한 뒤에만 후보를 DELIVERED로 바꿉니다.

노트북 기본 센서는 work/break 활동을 직접 분류하지 않습니다. 상체 6관절의 정규화된 초당 이동량에서 `upper_body_still`/`upper_body_active`와 자세 전환을 관찰하며, 안정된 상태는 기본 2초 유지 후 확정합니다. 조용함이나 상체 정지를 집중/휴식으로 단정하지 않습니다.
전체 화면 움직임은 320×240 회색 영상의 평균 절대 차이를 255와 관측 간격(초)으로 나눈 뒤 0..1로 제한한 값입니다. 관측 간격이 0.01초 미만 또는 3초 초과면 값이 없습니다. 상체 관절 움직임은 별도 측정이며 어깨 폭과 시간으로 정규화합니다.
노트북 모드는 최신 화면 움직임/변화량을 요구하고 설정 상한 이상이면 기다립니다. Feature 4.0은 유효한 상체 움직임과 자세 전환 안정화 조건도 사용합니다. 화면 움직임 하한·상한·변화량 상한은 YES/NO 기반 최적화 대상입니다.
사진/화면 속 얼굴 오탐과 옆얼굴/어두운 환경의 미검출은 가능하므로 미리보기로 구도를 확인해야 합니다.

### 직접 수정할 위치

| 파일 | 수정할 것 |
| --- | --- |
| laptop_settings.json | 장치 번호, 큰 소리 차단 RMS, VAD 임계값, 음성/전사 모델, echo tail |
| settings.json | 무음/Window/TTL/Cooldown, 질문 문구, 응답 원문 저장 여부 |
| laptop_sensors.py | 실제 장치→SensorSnapshot 변환. 다른 팀 인식 결과로 교체할 경계 |
| laptop_voice.py | VAD/전사/음성 생성/실제 재생 ACK |
| laptop.py | 실제 장치와 기존 Agent의 실행/종료, 미리보기 |
| predictor.py | YES/NO/UNKNOWN 판단 규칙 |

카메라의 person_count는 몸/얼굴 감지 수의 큰 값과 몸통 관절 존재를 사용하는 **보이는 사람 수의 하한**이고 정확한 전체 인원 수가 아닙니다.
기본 노트북 로그의 `sensor_profile.profile_version=laptop-pose-v4`와 장치 설정에 측정 방법을 남깁니다. `pose_context_enabled=false`로 실행하면 노트북 profile은 `laptop-body-v3`입니다. `laptop-face-v2`는 이전 기록의 profile입니다.
나중에 팀원의 사람 검출기/VAD로 바꾸면 profile을 바꿔 서로 다른 측정 방식의 학습 데이터를 구분하세요.
허용률은 사용자가 지금 대화를 허용한 비율입니다. “사용자 성격의 proactive 정도”나 모든 상황의 모델 정확도를 의미하지 않습니다.
Rule이 YES였던 장면 위주로 수집되므로 NO 장면까지 평가하려면 별도의 연구 절차가 필요합니다.

새 PC에서만 필요한 장치 라이브러리를 설치하려면 다음처럼 작업 내부에 설치할 수 있습니다.
아래 목록은 기본 장치용입니다. 제공 설정의 `semantic_models=true`로 자세·환경음 모델을 사용하려면 `requirements-perception.txt`와 모델 파일도 준비해야 합니다. 이미 설치된 환경을 문서 갱신 때문에 다시 설치할 필요는 없습니다.

```powershell
$env:TEMP = "$PWD\proactive_v1\runtime\tmp"
$env:TMP = $env:TEMP
New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
.\venv\Scripts\python.exe -m pip install --no-cache-dir --target proactive_v1/runtime/deps -r proactive_v1/requirements-laptop.txt
.\venv\Scripts\python.exe -m pip install --no-cache-dir --target proactive_v1/runtime/deps -r proactive_v1/requirements-perception.txt
.\venv\Scripts\python.exe -B -m proactive_v1.setup_models
```

`setup_models`는 `model_manifest.json`의 크기·해시를 확인하며 `proactive_v1/runtime/models`에 모델을 준비합니다. `proactive/models`와 저장 위치가 다릅니다. 설치와 모델 다운로드는 네트워크를 사용하며 새 환경 설치 과정은 이번 자동 검증에 포함되지 않았습니다.

API 세션/VAD 형식은 [OpenAI Realtime 공식 문서](https://developers.openai.com/api/reference/resources/realtime/client-events#session.update),
출력 drain은 [sounddevice Stream 문서](https://python-sounddevice.readthedocs.io/en/0.5.3/api/streams.html),
기본 얼굴 분류기는 [OpenCV Haar 문서](https://docs.opencv.org/4.13.0/d7/d8b/tutorial_py_face_detection.html)를 기준으로 구현했습니다.

실제 호스트용 JSONL 프로세스는 다음과 같습니다.

```powershell
python -m proactive_v1 --settings proactive_v1/settings.json
```

기존 MindMate 설정의 사용자 ID/API 키와 `db/remote_memory_helper.py`를 사용합니다. 기본 DB는 `proactive_v1/runtime/agent.sqlite3`입니다. 새 .env나 API 키 파일을 만들지 않습니다. `--memory-file 경로`를 지정하면 원격 조회 대신 JSON 사실 목록을 읽습니다. 이 경우 완료 갱신은 메모리에만 적용되며 입력 파일은 변경하지 않습니다.

JSONL 모드는 센서·사용자·재생기 이벤트를 stdin으로 받고 출력 요청/처리 결과를 stdout으로 보냅니다. 장치를 직접 여는 노트북 모드는 위의 `--live` 진입점을 사용합니다. 둘 다 같은 Agent를 사용합니다.

## 최종 흐름

```text
장기기억 → 후보 Queue ───────────────────┐
카메라/마이크 → Context → Feature → Rule ┤
                                        ↓
YES + 후보 유효 + Cooldown 통과 → 허용 질문 예약/요청
                                → 실제 질문 재생 완료
                                → 응답 대기
                                  YES → 현재 상황/후보 재검사 → 본 알림
                                  NO  → 후보 유지 + 재질문 지연
                                  미응답/불명확 → 레이블 null + 대기
                                → 본 알림 실제 재생 완료
                                → 사용자 시점/유용성 평가 + SQLite/JSONL
```

질문의 상태와 후보의 상태는 별개입니다. 질문을 전달하거나 YES를 받았다고 후보를 DELIVERED/COMPLETED로 바꾸지 않습니다. 본 알림의 재생 완료에만 DELIVERED를 지정합니다.

## 먼저 수정할 설정

`settings.json`에 필요한 항목만 지정하면 나머지는 `config.py` 기본값을 사용합니다. 알 수 없는 키와 잘못된 값은 오류로 보고합니다. 수정 후 프로세스를 재시작합니다.

| 설정 | 기본값 | 역할 |
| --- | --- | --- |
| question_text | 지금 잠깐 이야기해도 괜찮을까요? | 내용이 섞이지 않는 공통 허용 질문 |
| quiet_seconds | 5초 | 질문 전 확인한 연속 무음 |
| pose_context_enabled | 제공한 JSON은 true | 상체 문맥과 Feature 4.0 사용. Settings 클래스 기본값은 false |
| upper_body_still_threshold / upper_body_block_threshold | 0.08 / 0.5 | 상체 정지 근거·큰 관절 움직임 차단 |
| pose_transition_settle_seconds | 2초 | 자세 전환 뒤 안정화 대기 |
| permission_timeout_seconds | 15초 | 실제 질문 전달 후 응답 대기 |
| permission_grant_seconds | 30초 | YES를 알림에 사용할 수 있는 시간 |
| output_ack_timeout_seconds | 제공한 JSON은 60초 | 생성/실제 재생 ACK 대기. 클래스 기본값은 30초 |
| cooldown_seconds | 300초 | 새 허용 질문 사이 간격 |
| decline_retry_seconds | 600초 | NO 뒤 같은 후보 재질문 지연 |
| unanswered_retry_seconds | 300초 | 미응답/허용 만료/알림 실패 뒤 재질문 지연 |
| memory_refresh_seconds | 300초 | 센서 수신과 분리한 기억 조회 주기 |
| tick_interval_seconds | 1초 | 주기 판단/timeout 검사 |
| record_response_text | 제공한 JSON은 true | 허용 응답 전사 문장 저장 여부. Settings 클래스 자체 기본값은 false |

추가 Window/TTL/신뢰도/활동 명칭 설정은 `config.py`에 있습니다. 영상/음성 원본은 저장하지 않습니다.

## MindMate 호스트에 연결

```python
import threading
from state import send_event, session_state
from proactive_v1.config import Settings
from proactive_v1.runtime import ProactiveRuntime

runtime = ProactiveRuntime.from_mindmate(
    send_event,
    lambda: session_state.is_connected
            and session_state.is_session_configured
            and not session_state.is_responding,
    settings=Settings.from_json("proactive_v1/settings.json"),
)
stop = threading.Event()
worker = threading.Thread(target=runtime.run, args=(stop,), daemon=True)
worker.start()

# 센서 팀이 제공한 경량 인식 결과
runtime.handle_event({"type": "sensor", "snapshot": {
    "timestamp": "2026-10-15T12:00:00+09:00",
    "person_count": 1, "motion_score": 0.1,
    "speech_activity": False, "sound_rms": 0.002, "activity_state": "break"
}})

# 종료: 외부 콜백/재생을 먼저 중단한 다음 worker와 DB를 정리
stop.set()
worker.join()
runtime.agent.store.close()
```

예시 timestamp는 실제 센서의 관측 시각으로 바꿔야 합니다. 센서/전사 callback은 `runtime.handle_event` 또는 `runtime.on_realtime_event`로 연결합니다. async 호스트에서는 동기 호출을 `asyncio.to_thread`로 분리합니다. 원격 기억 조회와 출력 함수는 Agent lock 밖에서 실행하므로 센서/ACK 처리를 기다리게 하지 않습니다.

한 사용자 DB에는 운영 프로세스 하나를 사용합니다. 같은 프로세스의 중복 Agent 생성은 살아 있는 질문을 재시작으로 오해하지 않도록 방어하지만 여러 운영 프로세스의 수명 관리를 지원하는 서비스는 아닙니다.

### Realtime 연결 시 필수 처리

- `response.create`는 `conversation="none"`, `input=[]`, `tools=[]`를 사용합니다. 기존 대화와 도구 호출이 허용 질문에 섞이지 않게 합니다. [OpenAI 공식 API 형식](https://developers.openai.com/api/reference/resources/realtime/client-events#response.create).
- `response.created.response.metadata.proactive_output_id`와 실제 response ID를 연결합니다. 해당 이벤트를 `runtime.on_realtime_event`에 전달하면 `runtime.output_for_response(response_id)`로 출력 ID를 얻습니다.
- 첫 오디오 재생 **직전** `agent.prepare_playback(output_id)`를 호출합니다. False이면 재생하지 않습니다. True이면 질문 직전 Feature를 고정하고 재생 시작을 한 번만 예약합니다.
- 실제 스피커 재생 완료 후 `agent.confirm_delivery(output_id, delivered=True)`를 호출합니다. 확실한 미전송은 False입니다. `response.done`만으로 재생 성공을 기록하지 않습니다.
- 발화 시작/음성 전사 이벤트를 `runtime.on_realtime_event`로 전달합니다. 발화 시작 때 질문 ID를 고정하므로 늦은 전사를 새 질문에 붙이지 않습니다. 전사가 도착했을 때 현재 질문 ID를 임의로 붙이면 안 됩니다.
- 허용 질문을 제어하는 동안 VAD의 자동 응답 생성(`create_response=True`)이 별도 응답을 만들지 않도록 호스트에서 끕니다. 현재 기존 `session_config.py`는 VAD 사용 시 True입니다. 기존 파일은 수정하지 않았으므로 호스트가 세션 설정/응답 소유권을 연결해야 합니다.
- 기존 입력 오디오 전사 또는 팀원의 인식 결과가 있어야 음성 YES/NO를 받습니다. 새로운 Whisper/로컬 LLM은 포함하지 않습니다.

Realtime 모델이 문구를 그대로 읽는 것은 지시 기반입니다. 정확한 고정 문구 재생이 필요하면 `CallbackOutputAdapter`에 기존 TTS/재생기를 연결합니다.

## JSONL 이벤트 계약

각 이벤트는 JSON 한 줄입니다. 질문/본 알림 출력은 아래처럼 별도 ID/종류를 가집니다.

```json
{"type":"output_request","kind":"PERMISSION","output_id":"출력 ID","probe_id":"질문 ID","candidate_id":"후보 ID","content":"지금 잠깐 이야기해도 괜찮을까요?"}
```

호스트가 보내는 주요 이벤트:

```json
{"type":"sensor","snapshot":{"timestamp":"실제 ISO 시각","person_count":1,"speech_activity":false,"sound_rms":0.002}}
{"type":"playback_start","output_id":"출력 ID"}
{"type":"delivery","output_id":"출력 ID","delivered":true}
{"type":"permission","probe_id":"질문 ID","response_id":"고유 사용자 turn ID","text":"네"}
{"type":"completion","candidate_id":"후보 ID","text":"그거 이미 끝냈어."}
{"type":"feedback","output_id":"질문 출력 ID","text":"질문받기 괜찮은 시점이었음","question_timing_label":"YES"}
{"type":"feedback","output_id":"본 알림 출력 ID","text":"시점은 불편했지만 유용했음","notification_timing_label":"NO","helpfulness_label":"YES"}
{"type":"metrics"}
```

`playback_start`의 allowed=True를 확인한 뒤 재생합니다. `output_request`는 접수 요청이지 실제 발화가 아닙니다. delivered에는 문자열이 아니라 JSON true/false가 필요합니다. `tick`은 수동 즉시 판단, `cancel`은 candidate_id로 명시적 취소입니다.

## 응답 규칙과 데이터 의미

- “네/응/괜찮아/말해” 등 명확한 허용은 YES, “아니요/지금 바빠/나중에”는 NO입니다.
- 미응답, ASR 실패, “글쎄” 등은 null/UNKNOWN입니다. 불명확한 turn ID도 재사용을 막습니다.
- “그 알림은 필요 없어”는 내용 거절로 후보를 취소하며 타이밍 NO를 만들지 않습니다.
- 작업 완료는 `handle_completion`에 “완료했어/끝냈어” 등 명시적 답변으로 전달합니다. “네”로 작업을 완료하지 않습니다.
- 질문 전달 ACK 전, 응답 시간 만료 후, 다른 질문 ID의 응답은 허용으로 사용하지 않습니다.
- YES 후에도 현재 사용자 부재/발화/센서 TTL 초과/후보 변경을 재검사합니다. 응답 음성 때문에 최근 speech 비율이 높아졌다는 이유만으로 유효한 YES를 거부하지 않습니다.
- 재시작 이전의 YES는 알림에 재사용하지 않습니다. 전송 중 종료/ACK 불명은 UNKNOWN으로 보존하며 호스트 확인 없이 자동 재전송하지 않습니다.

SQLite에는 판단 Feature/버전/설정/센서 profile, Rule 예측, 질문과 본 알림 출력, permission_label과 응답 시각/출처, question_timing_label, notification_timing_label, helpfulness_label을 따로 저장합니다. `timing_label`은 기존 호환 필드입니다. 제공한 settings.json은 허용 응답의 전사 원문 저장을 켰습니다. 완료 동기화 응답과 사용자 평가 문장은 별도로 저장합니다. 기존 DB는 표/컬럼을 추가해 읽으며 과거 데이터를 삭제하지 않습니다.

```powershell
python -m proactive_v1 --metrics
python -m proactive_v1 --export runtime/permission.jsonl --target permission
python -m proactive_v1 --export runtime/question-timing.jsonl --target question_timing
python -m proactive_v1 --export runtime/notification-timing.jsonl --target notification_timing
python -m proactive_v1 --export runtime/helpfulness.jsonl --target helpfulness
python -m proactive_v1 --export runtime/all-decisions.jsonl --target all
```

permission 데이터셋은 질문 직전 Feature와 사용자의 명확한 YES/NO를 묶습니다. question_timing은 질문 시점, notification_timing은 본 알림 시점, helpfulness는 알림 내용의 도움 여부로 서로 다른 학습 목표입니다. 기존 `--target timing`도 지원하며 본 알림의 호환 timing_label을 내보냅니다. all은 미평가 WAIT/IGNORE도 포함하지만 label=null입니다. Rule 예측을 정답으로 복사하지 않습니다. 데모 파일 DB와 운영 DB는 분리해서 사용합니다. CLI `--export`는 같은 출력 경로가 있으면 덮어쓰므로 보존할 자료에는 새 파일 이름을 지정하세요.

## 음성 활동과 소리 크기의 독립 특징 / 저장 위치

Feature **2.0**부터 `speech_activity`/`speech_active_now`는 서버 VAD 결과만 뜻합니다.
마이크의 RMS는 `SensorSnapshot.sound_rms`로 따로 전달합니다. 큰 소리 때문에 VAD 비율을 올리지 않습니다.

| Feature | 의미와 단위 |
| --- | --- |
| speech_active_now / speech_ratio_60s | 현재 VAD 결과 / 시간 가중 VAD 활성 비율 |
| silence_duration_sec | 연속적으로 VAD가 비활성인 시간(초) |
| sound_rms_now | 최신 0.1초 오디오 블록 RMS, 정규화된 0..1 디지털 진폭 |
| sound_dbfs_now | 20×log10(RMS), 물리적 dB SPL이 아님. RMS=0은 -inf 대신 null |
| mean_sound_rms_60s | 유효 관측 시간을 가중한 블록 RMS 평균 |
| loud_sound_now | 현재 RMS ≥ 임계값인지 |
| loud_sound_ratio_60s | 최근 유효 시간 중 RMS ≥ 임계값인 시간 비율 |
| quiet_sound_duration_sec | RMS가 기준보다 작은 상태를 연속 관측한 시간(초) |
| sound_data_age_sec / sound_window_coverage | 소리 크기 관측의 나이 / 분석 구간의 관측 비율 |

노트북 규칙에는 `laptop_settings.json`의 `sound_block_rms=0.015`를 그대로 주입합니다.
현재 VAD 활성 또는 현재 RMS ≥0.015이면 NO입니다. 최근 VAD/큰 소리 비율이 각각 40% 이상이어도 NO입니다.
기본 fallback YES에는 VAD와 RMS 조건 모두의 20초 연속 안정 구간과 각각 10% 이하 비율이 필요합니다.
노트북은 RMS가 누락/오래됨이면 UNKNOWN으로 대기합니다. 기존 음성 전용 Adapter는 `require_sound_features=false` 계약을 사용할 수 있습니다.
YES 응답 뒤에도 현재 VAD와 RMS를 다시 검사하며, 재생 직전 TTL에는 판단 중 지연 시간도 반영합니다.
RMS=0.015는 약 -36.5dBFS이며 환경 보정이 끝난 값이 아닙니다. VAD 자체의 말소리/잡음 구분 한계도 유지됩니다.

| 실행 | 실제 저장 파일 |
| --- | --- |
| 일반 노트북/기본 JSONL | `D:\Mind\mindmate\proactive_v1\runtime\agent.sqlite3` |
| --trial-reminder | `D:\Mind\mindmate\proactive_v1\runtime\laptop-trial.sqlite3` |
| 노트북 --memory-file | `D:\Mind\mindmate\proactive_v1\runtime\laptop-file.sqlite3` |
| --db 지정 | 지정한 proactive_v1 내부 SQLite 파일 |
| --demo 기본 | 메모리 DB. 종료하면 사라짐. --db로 파일 저장 가능 |

SQLite `decisions.payload`에는 매 판단의 Feature/버전/설정, 예측/이유, 최종 행동, 실제 재생 결과,
질문 직전 Feature와 사용자 YES/NO/응답 전사, 평가가 저장됩니다. 실제 질문 재생 시 Feature를 다시 고정합니다.
`candidates`에는 후보 상태, `permission_probes`에는 질문 상태, `permission_response_events`에는 turn 중복 방지 정보가 저장됩니다.
센서 원본/모든 0.1초 Snapshot은 디스크에 누적하지 않습니다. Snapshot은 제한된 RAM 기록이고 판단 로그는 기본 약 1초마다 쌓입니다.

```powershell
# 현재 시험 DB 집계: 실제 응답/전달 수 확인
.\venv\Scripts\python.exe -m proactive_v1 --db runtime/laptop-trial.sqlite3 --metrics
# YES/NO가 있는 허용 학습 데이터만 JSONL로 추출
.\venv\Scripts\python.exe -m proactive_v1 --db runtime/laptop-trial.sqlite3 --export runtime/permission-data.jsonl --target permission
# WAIT/IGNORE와 미평가까지 포함한 전체 판단 데이터
.\venv\Scripts\python.exe -m proactive_v1 --db runtime/laptop-trial.sqlite3 --export runtime/decision-data.jsonl --target all
```

이미 실행 중이면 종료 후 재실행해야 새 Feature가 적용됩니다. 기존 Feature 1.0 로그/응답은 변경하지 않습니다.
1.0은 VAD와 큰 소리 차단이 합쳐져 있었고 RMS 숫자는 별도로 저장하지 않았으므로 과거 RMS를 복원할 수 없습니다.
학습 시 같은 feature_schema_version과 sensor_profile만 선택하고 과거 레코드에 누락된 RMS/움직임을 0으로 채우지 마세요. 제공 설정의 새 노트북 관측은 4.0/laptop-pose-v4입니다. 상체 문맥을 끈 노트북은 3.0/laptop-body-v3이며, 이전 얼굴 기반 자료와 Mock 데모의 `mock-audio-v2`도 각각 구분합니다.

지표에는 질문 전달 수, YES/NO/미평가 수, 응답률, 허용률, 본 알림 전달 수, 실제 시점/유용성 평가 분모와 비율이 있습니다. YES로 판단해 질문한 표본의 허용률은 전체 상황의 예측 정확도가 아닙니다. 수집 모드는 질문 기준을 다르게 배정해 표본을 넓히지만 모든 상황을 대표하지는 않습니다. 개인화는 사용자 레이블을 사용하는 Grid Search이며 신경망/Random Forest/XGBoost 학습은 하지 않습니다.

## Feature/정책을 직접 수정하려면

| 파일 | 수정할 책임 |
| --- | --- |
| settings.json / config.py | 문구, 무음/TTL/대기/Cooldown/Window 임계값 |
| memory.py | 기존 사실 검색과 일정/미완료 추출 |
| context.py | Snapshot 검증과 시간/개수 제한 History |
| features.py | 시간 가중 Feature 계산; 변경 시 모델/로그 스키마도 확인 |
| predictor.py | YES/NO/UNKNOWN 규칙 |
| permission.py | 질문 상태, 응답 문구, timeout/거절 정책 |
| agent.py | 전체 단계 순서, YES 후 검사, 출력 직전 준비 |
| output.py / runtime.py | 기존 재생기/Realtime/센서/사용자 입력 연결 |
| storage.py | SQLite, 원자적 예약, 로그/데이터셋/지표 |
| tests/test_proactive_v1_pipeline.py | 단일 파이프라인의 핵심 통합 검증 |

Feature 스키마는 `pose_context_enabled=true`이면 4.0, 이를 끄고 `require_motion_features=true`이면 3.0, 둘 다 끄면 2.0입니다. 파이프라인 로그 스키마는 3.0입니다. 노트북 호스트는 음향·움직임 필수 검사를 켜며, 제공 JSON은 상체 문맥도 켭니다. Mock 데모는 별도 Settings를 사용합니다. 새 로그에는 기본/실제 판단 설정, 정책 버전·수집 배정·연구 질문 판단·응답 방식, 최초 판단과 재생 직전 특징을 저장합니다.

관측은 다음 표본 또는 최대 5초까지만 유지하며 평균은 `Σ(값×유효 시간)/Σ유효 시간`입니다. 기본 60초 Window의 50% 이상을 관측해야 평균을 반환합니다. 누락/공백은 무음이나 부재로 계산하지 않습니다. 기본 보존 120초/4,096건, 필수 관측 TTL 10초입니다. motion은 팀이 합의한 0..1 정규화 값이고 집중/감정으로 해석하지 않습니다.

Rule은 필수 정보 부족이면 UNKNOWN, 부재/현재 발화/지속 대화/관측된 작업이면 NO입니다. 충분한 무음과 최근 휴식 전환/복귀 또는 충분한 무음 이력이 있을 때만 YES입니다. 중요한 마감이라도 질문 규칙을 강제 우회하지 않습니다.

## 현재 검증 범위

2026-10-25 리팩토링 검증에서 **117개 중 116개 통과**, 1개 실패했습니다. `test_gui_button_saves_current_question_and_disables_duplicate_submission`이 `self.ask()`에서 `ASK_PERMISSION` 대신 `IGNORE`를 받아 실패하며 변경 전후 결과가 같습니다. 전체 테스트가 성공한 상태는 아닙니다.

코어·임시 SQLite·JSONL·Mock 센서/음성 경계를 검사하고 `--help`, `--demo`, 설정·모델 참조 경로를 확인했습니다. 최근 검증에서는 실제 카메라·마이크·스피커·모델 추론·Realtime/기억 서버와 실제 GUI 사용자 상호작용을 재검증하지 않았습니다. 자동 테스트의 사용자 응답은 Mock입니다. 상세 결과는 [공개 테스트 가이드](../docs/testing.md)에 있습니다.

이전 문서의 50초/65초 노트북 시험은 과거 기록입니다. 당시 장치/Realtime/시험 음성 재생 확인과 얼굴 미검출에 따른 UNKNOWN 대기가 기록되어 있으나, 현재 환경의 실행 보장이나 실제 사용자의 전체 YES/NO 실험 검증으로 해석하지 않습니다. 사용자 신원 식별과 자유로운 행동/집중 분류는 구현하지 않았습니다.

자유로운 한국어 일정 해석/문구가 다른 의미론적 중복/검색에서 사라진 기억의 삭제 확정은 지원하지 않습니다. 실제 사용자 데이터로 임계값을 보정하고 연구 로그 보존/접근 정책을 정해야 합니다. 원격 기억 직접 완료 수정 API가 없어 기존 완료 메모 저장/추출과 로컬 COMPLETED를 사용합니다.


자동 테스트는 루트 `mindmate`에서 아래처럼 실행합니다. 임시 DB도 프로젝트 안에 만들고 기존 운영 DB는 사용하지 않습니다.

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONIOENCODING = 'utf-8'
$testTemp = Join-Path $PWD 'proactive\.tmp\tests'
New-Item -ItemType Directory -Force -Path $testTemp | Out-Null
$env:TEMP = $testTemp
$env:TMP = $testTemp
.\venv\Scripts\python.exe -B -m unittest discover -s proactive_v1/tests -v
```

`tests/test_proactive_v1_pipeline.py`는 후보·질문·ACK·응답·저장·GUI 경계, `test_multimodal.py`는 음향·움직임·환경음 특징, `test_pose_feedback.py`는 상체 문맥과 질문/알림 평가 분리를 확인합니다.
