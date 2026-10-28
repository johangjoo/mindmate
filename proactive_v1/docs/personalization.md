> 이 문서는 얼굴 전용 2.0 개인화 설계 기록입니다. 최신 3.0 모델·2,520개 탐색 조합·화면 YES/NO·다양한 상황 수집은 [멀티모달 수집 설명](multimodal.md)을 따르세요.

# YES/NO 개인화와 코드 구조 — 직접 수정하기 위한 안내

목표: 실제 질문 직전 특징과 사용자의 YES/NO로 규칙을 비교하고, 화면에서 검증·적용·복원한다.
기존 Agent/SQLite/Tk를 재사용한다. 장치·Realtime 구현은 재작성하지 않는다.

## 설계
- calibration.py: 실제 전달된 질문의 레이블 정제, 시간순 학습/검증, 유한 Grid Search.
- personalization.py: 동일 SQLite에 정책 버전과 보고서 보관, 동시 변경 검사, 적용/복원/수집 설정.
- tuning_panel.py: 기존 화면에서 여는 개인화 창. 계산과 DB 작업은 작업 스레드에서 수행.
- agent.py: 정책 버전을 읽고 질문 예측에 적용. 재생 직전에는 예약 당시 정책으로 다시 확인.
- 최적화는 무음 5/8/12/20/30초 × 음성 비율 .1/.2/.3 × 큰 소리 비율 .1/.2/.3.
- RMS, VAD 모델, 관측 최신성, 사용자 존재, 현재 음성 차단, cooldown은 최적화하지 않는다.
- 수집 모드는 후보가 있을 때 5/10/20초 조건을 배정한다. 배정은 질문 시도 동안 고정한다.
- 자동 적용하지 않는다. 데이터 부족/검증 미달이면 적용할 수 없다. 복원도 새 버전으로 기록한다.
- 구버전/합성 센서/무응답/미전달/질문 이후 특징은 학습에서 제외한다.
- 반복 질문으로 기존 후보 상태를 되돌리지 않는다. 사용자가 시험 후보를 명시적으로 추가할 수 있다.

## 구현 및 검증 순서
1. 정제/시간 분할/불충분 데이터/검증 통과 및 실패 회귀 테스트.
2. 최적화와 SQLite 정책 버전 구현, 적용 충돌과 복원 테스트.
3. Agent 수집 모드 및 재생 직전 정책 일치 테스트.
4. Tk 개인화 창 연결, 가짜 장치로 화면 검증.
5. 실제 DB는 읽기 전용으로 자료 수 확인, 현재 설정 자동 변경 없음.
6. 구조/기술 근거 문서 작성, 중복 계획 문서와 일회성 진단 스크립트 정리.

새 ML 서버/학습 프레임워크는 도입하지 않는다. 검증 수치는 관측된 응답 표본에 한정하며
전체 상황의 개입 성능으로 주장하지 않는다. 충분한 데이터 기준은 운영 시작을 위한 하한이며
통계적 성능 보장이 아니다.

## 전체 흐름을 쉽게 보기

```text
장기기억 → memory.py → 알려줄 후보 → storage.py의 후보 Queue
                                              │
카메라 ─ OpenCV 얼굴/움직임 ─┐                 │
마이크 ─ NumPy RMS ─────────┼→ laptop_sensors.py
마이크 ─ Realtime 서버 VAD ─┘        │          │
                              SensorSnapshot   │
                                    ↓          │
                              context.py       │
                           최근 관측 기록 유지 │
                                    ↓          │
                              features.py      │
                    무음 시간 / 말소리·큰소리 비율
                                    ↓          ↓
개인화 정책 ───────────────→ predictor.py → agent.py
personalization.py          규칙 YES/NO/UNKNOWN   │
                                                 ↓
                           후보 있음 + 질문 가능한 상황
                                                 ↓
                          laptop_voice.py: 허용 질문 재생
                                                 ↓
                     한국어 전사 → permission.py: 사용자 YES/NO
                                   │                  │
                                  YES                 NO
                                   ↓                  ↓
                          최신 상황 확인 후 알림    후보 대기
                                   └────────┬─────────┘
                                            ↓
                             SQLite: 질문 특징 + 사용자 응답
                                            ↓
                              calibration.py: 정제/최적화/검증
                                            ↓
                             tuning_panel.py: 결과 확인/적용
                                            ↓
                              personalization.py: 새 정책 버전
```

카메라와 마이크가 기억 후보를 자동 생성하지 않습니다. 수집용 시험 후보는 사용자가 화면의
버튼으로 명시적으로 추가한 것만 사용합니다. 기존 기억 후보가 있으면 그 후보를 사용합니다.

## 어떤 모델과 기술을 쓰는가

| 역할 | 실제 구현 | 채택 이유와 한계 |
|---|---|---|
| 얼굴 관측 | OpenCV `CascadeClassifier`, `haarcascade_frontalface_default.xml` | 설치된 사전학습 분류기를 CPU에서 사용. 새 얼굴 모델을 학습하지 않음. 정면 얼굴 위주이며 미검출은 UNKNOWN |
| 움직임 | 320×240 회색 프레임의 평균 절대 차이 / 255 | 가벼운 변화량. 자세/집중도/감정을 뜻하지 않음 |
| 마이크/스피커 | sounddevice(PortAudio), 제한된 RAM 큐 | 노트북 기본 장치를 사용, 원본을 무제한 저장하지 않음 |
| 소리 크기 | NumPy `sqrt(mean(samples²))`, dBFS=`20log10(RMS)` | 정규화된 디지털 신호의 크기. 실제 공간의 dB SPL은 아님 |
| 말소리 활동 | OpenAI Realtime `server_vad`, 현재 threshold=0.5 | 발화 시작/종료 이벤트를 사용. 자체 VAD 모델을 학습하거나 화자를 식별하지 않음 |
| 사용자 응답 전사 | 현재 설정 `gpt-4o-mini-transcribe` | 한국어 음성을 텍스트로 바꾼 후 permission.py에서 명시적 YES/NO를 분류 |
| 음성 질문/알림 | 기존 `config.MODEL`과 Realtime WebSocket | 코드 기본값은 `gpt-realtime-mini`; 실제 모델은 기존 환경 설정에 따름. 자동 응답은 끄고 요청한 출력만 재생 |
| 지금 질문 가능한가 | `RuleBasedPredictor` | 조건과 이유를 읽을 수 있는 규칙. 카메라 이미지나 기억을 LLM에 보내 개입 여부를 판단하지 않음 |
| 개인별 임계값 최적화 | Python 표준 라이브러리 `itertools.product` 기반 Grid Search | 45개 정도의 작은 조합을 전부 비교하므로 GPU/새 서버/scikit-learn 설치 불필요 |
| 저장/화면 | SQLite, Tkinter/ttk, 작업 스레드 | 기존 기술 재사용. UI가 최적화/DB 작업 때문에 멈추지 않도록 분리 |

얼굴 분류기와 전사/음성 모델은 기존 사전학습 모델을 사용하는 부분입니다. 이번에 사용자 데이터로
조정하는 것은 **규칙의 임계값 세 개**입니다. Random Forest, XGBoost, 신경망, 베이지안 최적화 모델은
이번 구현에 포함하지 않았습니다. Grid Search는 모델 이름이 아니라 파라미터 탐색 방법입니다.

## 최적화할 값과 고정하는 값

| 설정 키 | 의미 | 비교하는 값 |
|---|---|---|
| `fallback_silence_seconds` | VAD 비활성·작은 소리가 모두 지속된 최소 시간 | 5, 8, 12, 20, 30초 |
| `quiet_speech_ratio` | 최근 분석 구간의 말소리 시간 비율 상한 | 0.1, 0.2, 0.3 |
| `quiet_loud_sound_ratio` | 최근 분석 구간의 큰 소리 시간 비율 상한 | 0.1, 0.2, 0.3 |

5×3×3=45개 격자에 현재 기준을 추가해 비교합니다. 현재 기준이 격자와 같으면 같은 조합이
한 번 더 평가될 수 있으나 결과는 같습니다. 화면에서 세 값을 직접 선택해 검증할 수도 있습니다.

현재 발화, 현재 RMS≥0.015, 사용자 관측 부족, 오래된 센서, 지속 음성/큰소리 비율≥0.4 등의
차단 조건은 유지합니다. 기본 quiet_seconds=5초도 유지합니다. 실제 숫자는 기존 설정에 따릅니다.
RMS 기준을 바꾸면 과거의 큰 소리 비율/지속 시간을 다시 계산해야 하는데 원본 오디오를 저장하지
않으므로 이번 최적화에서 RMS를 변경하지 않습니다. 수집 간격도 최적화 대상이 아닙니다.

## 학습에 넣는 데이터

`decisions`와 `permission_probes`를 연결해 최신 질문 10,000개까지 읽습니다.
매초 생성되는 WAIT 기록을 정답처럼 학습하지 않습니다. 다음 조건을 확인합니다.

- Feature 버전 2.0, `laptop-face-v2` 실장치 프로필.
- 사용자 응답 출처 USER, 명확한 YES 또는 NO. 무응답/모호한 응답 제외.
- 질문 실제 전달 DELIVERED, `probe_executed=true`.
- `feature timestamp ≤ 재생 시작 ≤ 전달 완료 ≤ 응답 시각`.
- 재생 시점에도 관측이 최신이며 필수 수치가 정상 범위.
- 장치/VAD/RMS/분석 구간 등 측정 환경이 동일함.

Mock 센서, 이전 혼합 음성 특징, 미래/오래된 특징, 미전달 질문은 제외 이유별로 집계합니다.
시험 **기억**을 사용했더라도 실제 장치로 질문하고 사용자가 응답한 것은 허용 시점 자료가 될 수
있습니다. 합성 **센서/응답**을 실제 사용자 데이터로 섞지는 않습니다. 사용자별 DB를 구분해서
실행해야 하며, 얼굴로 사용자 신원을 구분하는 기능은 없습니다.

`feature_vector`는 답변 직전이 아니라 **질문 재생 직전**에 고정합니다. 사용자의 대답 중 음성을
학습 입력에 포함하지 않습니다. 시스템 예측과 사용자 레이블은 다른 필드입니다.

## Grid Search가 선택하는 방법

1. 유효 질문을 재생 시각 순으로 정렬합니다.
2. 앞 70%는 선택용 학습 자료, 뒤 30%는 검증 자료로 둡니다.
3. 두 구간의 Feature가 겹치지 않도록 검증 시작 직전 분석창 길이(기본 60초)의 학습 자료를 제외합니다.
4. 각 후보 기준으로 학습 자료의 질문 여부를 다시 계산합니다.
5. 아래 손실이 가장 작은 조합을 고릅니다. 같은 점수이면 기존 설정에 가까운 것을 선택합니다.
6. 선택한 한 조합을 검증 자료에서 기존 기준과 비교합니다. 검증 결과로 다음 후보를 자동 선택하지 않습니다.

```text
FP = 사용자는 NO라고 답했는데 규칙은 질문하겠다고 판단한 수
FN = 사용자는 YES라고 답했는데 규칙은 기다리겠다고 판단한 수
손실 = (2 × FP / 실제 NO 수 + FN / 실제 YES 수) / 3
```

클래스별 비율을 써서 YES/NO 수 차이를 완화하고, 사용자 NO에 질문하는 오류를 두 배로 봅니다.
규칙 NO와 UNKNOWN은 모두 질문하지 않는 행동으로 평가하며, 새로운 사용자 정답은 만들지 않습니다.

적용하려면 최소 40개·3개 날짜의 자료, 학습/검증 각각 YES/NO 5개 이상이 있어야 합니다.
또한 검증 손실이 0.03 이상 줄고, NO에 질문하는 비율이 증가하지 않으며, 질문 예측이 5개 이상이고
그중 실제 YES가 80% 이상이어야 합니다. 이 수치들은 **프로젝트에서 선택한 초기 운영 기준**이며
논문에서 입증된 보편적 기준이나 통계적 성능 보장은 아닙니다. `calibration.py` 상단 상수에 모았습니다.

과거에 질문한 상황만 정답이 있으므로 선택 편향은 남습니다. 수집 모드도 모든 행동을 무작위로
질문하지 않으므로 전체 상황의 정확도를 추정하지 않습니다. 동일 검증 구간을 보며 반복해서 수동
튜닝하면 과적합될 수 있습니다. 이후 날짜의 새로운 응답으로 재검증하는 과정이 필요합니다.

## 데이터 수집 모드는 무엇이 다른가

수집을 켜면 후보별 질문 기회에 무음 기준 **5/10/20초** 중 하나를 배정하고,
최근 말소리·큰 소리 비율 상한을 각각 **30%**로 사용합니다. 세 arm의 배정 확률은 각각 1/3입니다.
저장한 난수 seed, 후보 ID, 직전 질문 ID의 hash로 결정하므로 tick마다 다시 뽑지 않고 재시작에도
배정이 유지됩니다. 실제로 질문까지 도달할 확률은 상황과 arm에 따라 다릅니다.
기록의 `assignment_probability`는 **arm 배정 확률**이며 질문/응답 관측 확률이 아닙니다.

기억 후보, 현재 발화/큰소리/센서 최신성, 기존 cooldown, 거절 후 대기는 그대로 검사합니다.
추가 수집 질문 간격은 300~3600초이며 실제 간격은 기존 cooldown보다 짧아지지 않습니다.
수집을 켜도 후보가 없으면 IGNORE입니다. 자동으로 반복 후보를 생성하지 않습니다.
시험 후보는 버튼으로 1개씩 추가하고, 미완료 시험 후보가 이미 있으면 중복 추가를 막습니다.
시험 후보는 24시간 유효하며 완료 처리는 로컬에만 저장합니다.

## 적용·복원·로그

- `settings.json`: 기본 판단 설정. 최적화가 직접 덮어쓰지 않습니다.
- `laptop_settings.json`: 장치/VAD/RMS 설정. 이번 최적화 대상이 아닙니다.
- `policy_versions`: 적용한 임계값, 수집 켜짐/간격, 변경 시각, 버전 번호, 복원 출처.
- `calibration_reports`: 자료 수/제외 이유, 학습/검증 질문 ID, 자료 hash, 비교 수치, 적용 차단 이유.
- `decisions.payload`: 기존 특징/응답에 `base_settings`, 실제 `settings`, `policy`를 추가.

`policy`에는 버전, 운영/수집 여부, 실제 파라미터, 수집 arm과 배정 ID/확률을 기록합니다.
적용 시 현재 정책 버전, 환경, 응답 자료 hash를 다시 비교합니다. 바뀌었으면 재검증해야 합니다.
정책 변경은 기존 행 삭제 없이 새 버전을 추가하며, 복원하면 수집 모드는 꺼집니다.
실행 중 Agent는 다음 tick에서 정책을 읽습니다. 대기 중 질문의 정책이 바뀌면 재생 전 취소합니다.
실제 알림은 기존의 사용자 YES, 기한, 현재 상황 검사 뒤 전달합니다.
장치/측정 설정이 바뀌면 이전에 맞춘 임계값 대신 기본값으로 돌아가고 로그에 비호환을 표시합니다.

일반 DB: `D:\Mind\mindmate\proactive_v1\runtime\agent.sqlite3`
시험 DB: `D:\Mind\mindmate\proactive_v1\runtime\laptop-trial.sqlite3`
JSON 파일은 기존 화면 내보내기로 `runtime/exports`에 생성합니다. 정책/보고서의 원본은 위 SQLite
두 테이블이며 개인화 창의 하단 JSON으로 볼 수 있습니다.

## 어떤 파일을 고치면 되는가

```text
proactive_v1/
├─ __main__.py, runtime.py    실행 진입점/JSONL 호스트
├─ laptop.py                 노트북 장치와 Agent의 실행·종료
├─ laptop_sensors.py         카메라·마이크 관측 → SensorSnapshot
├─ laptop_voice.py           Realtime VAD/전사/실제 재생 ACK
├─ models.py, config.py      데이터 타입/기본 설정
├─ clock.py, context.py      가상 시간/최근 관측 관리
├─ features.py               시간 가중 특징 계산
├─ memory.py                 기억 Adapter/개입 후보 추출
├─ predictor.py              YES/NO/UNKNOWN 규칙과 이유
├─ agent.py                  후보·규칙·허용·출력을 연결
├─ permission.py             질문별 YES/NO와 시간 제한
├─ output.py                 Mock/Realtime 출력 인터페이스
├─ storage.py                후보/판단/응답 SQLite 저장
├─ calibration.py            사용자 레이블 정제/Grid Search/검증
├─ personalization.py        정책 버전·적용·복원·수집 배정
├─ dashboard.py              실시간 화면/기록 목록
├─ dashboard_data.py         읽기 전용 조회/JSON 내보내기
├─ tuning_panel.py           개인화 화면/백그라운드 작업
├─ demo.py                   가상 시간 통합 데모
├─ settings.json             기본 판단/질문 간격 설정
├─ laptop_settings.json      실제 장치/VAD/RMS 설정
├─ run_laptop.ps1            기존 venv로 실행
├─ requirements-laptop.txt   실장치 전용 기존 의존성
├─ tests/test_proactive_v1_pipeline.py  핵심 회귀 테스트 한 파일
├─ docs/personalization.md   이 구조 설명
├─ docs/report.md            최신 구현/검증 보고
└─ runtime/                  사용자 DB/내보내기/필수 OpenCV 의존성
```

규칙 조건을 바꾸려면 `predictor.py`, 탐색 범위·검증 하한은 `calibration.py`, 수집 배정은
`personalization.py`, 화면 배치는 `tuning_panel.py`를 보면 됩니다. 공통 Feature는 `models.py`와
`features.py`에서 바꾸며 의미 변경 시 스키마 버전을 올려야 합니다.

## 기술 선택의 공식 근거

- [OpenCV Cascade Classifier](https://docs.opencv.org/4.13.0/db/d28/tutorial_cascade_classifier.html): XML 분류기와 다중 스케일 검출 사용 방식. 현재 설치된 4.x 방식에 맞춤.
- [OpenAI Realtime VAD](https://developers.openai.com/api/docs/guides/realtime-vad): server_vad 이벤트와 threshold, 자동 응답 설정. 우리 VAD는 서버가 제공하는 관측이며 사용자의 화자 신원을 보장하지 않음.
- [scikit-learn 파라미터 탐색 설명](https://scikit-learn.org/stable/modules/grid_search.html): 유한 조합 비교와 탐색에 쓰지 않은 데이터로 평가하는 원칙을 참고. 실제 구현은 표준 Python이며 GridSearchCV를 사용하지 않음.
- [scikit-learn TimeSeriesSplit 설명](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html): 과거로 선택하고 미래로 평가하며 gap을 두는 원칙 참고. 본 구현은 불규칙한 질문 시각에 맞춘 한 번의 시간순 holdout이며 TimeSeriesSplit 호출이나 다중 교차검증은 아님.

위 문서는 도구/검증 방법의 근거입니다. 5/10/20초, 40개, 80% 같은 제품 정책 숫자를 증명하는
자료로 사용하지 않습니다. 실제 개인에게 맞는지는 새 사용자 평가로 계속 확인해야 합니다.
