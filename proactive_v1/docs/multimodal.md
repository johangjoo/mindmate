# 몸·움직임·환경음으로 질문 시점을 배우는 구조

## 먼저 이해할 점

카메라 모델이 하는 일은 **무엇이 관측되는지**를 알려 주는 것입니다. 지금 질문해도 좋은지는 현재 규칙과 사용자의 실제 응답으로 판단합니다. 사람이 앉아 있다고 집중 중이라고 확정하지 않습니다. 얼굴이 안 보이더라도 몸 또는 신뢰할 수 있는 몸통 관절을 찾으면 사람 존재로 처리합니다. 모두 못 찾으면 부재라고 단정하지 않고 UNKNOWN입니다.

```text
카메라 → MobileNet SSD: 사람 몸·사물 / Haar: 얼굴 보조
       → MediaPipe Pose Lite: 관절 → 앉음·서 있음·누움 추정
       → OpenCV: 이전 영상과 밝기 차이 → 초당 움직임
마이크 → Realtime VAD: 말소리 여부 / NumPy: RMS·충격형 파형
       → YAMNet + LiteRT: 음악·타이핑 등 환경음 후보와 점수
                         ↓
SensorSnapshot → ContextManager → FeatureExtractor (스키마 3.0)
                         ↓
장기기억 후보 + 규칙 → 질문 → 사용자 YES/NO → YES일 때 알림
                         ↓
SQLite에 질문 직전 특징 / 규칙 예측 / 실제 응답을 따로 저장
                         ↓
시간순 학습·검증 → Grid Search → 화면에서 적용 또는 이전 버전 복원
```

## 어떤 기술을 왜 쓰나

| 기술 | 맡은 일 | 한계 |
|---|---|---|
| OpenCV DNN + MobileNet SSD | 얼굴과 무관한 사람 몸, 의자·병·TV 등 VOC 20종 검출 | 모든 사물을 인식하지 않음. 노트북/휴대폰은 해당 클래스 목록에 없음. 0.6 이상 결과 사용 |
| OpenCV HOG/SVM | SSD 파일이 없을 때 기본 몸 검출 | 전신 보행자에 적합. 앉은 사람·부분 몸에 약함. 사물은 UNKNOWN |
| Haar 얼굴 검출 | 몸 검출을 보조 | 얼굴 미검출은 사람이 없다는 뜻이 아님 |
| MediaPipe Pose Landmarker Lite | 몸의 관절 위치 추정 | 가려진 무릎/발목으로 앉음·서 있음을 단정하지 않음 |
| 자세 규칙 | 몸통 방향과 무릎 각도로 자세 추정 | 걷기·요리·공부 등의 행동 분류 모델이 아님. `*_estimate`로 기록 |
| NumPy/OpenCV | 움직임·변화량·RMS 계산 | 화면 변화는 사람만의 움직임이 아님. 조명/배경/로봇 회전에도 반응 |
| YAMNet + LiteRT | 0.975초 소리에서 521종 환경음 중 상위 후보 추론 | 0.5 미만이면 UNKNOWN. 점수는 검증된 정확도나 사용자 허용 확률이 아님 |
| 기존 Realtime VAD | 현재 말소리 여부와 음성 응답 연결 | 인터넷/API 필요. YAMNet의 Speech와 별도로 기록 |
| Python itertools.product | 규칙 임계값 조합을 모두 비교하는 Grid Search | 신경망 학습이 아님. 사물·자세·소리 유형은 현재 최적화 변수에 포함하지 않음 |
| SQLite / Tkinter | 판단·레이블·정책 저장 / 노트북 화면 | GUI 없는 Pi에서는 `--preview`를 빼고 실행 |

CPU에서 동작하며 TensorFlow 전체와 PyTorch를 추가하지 않습니다. 자세와 환경음 런타임은 선택 의존성입니다. `laptop_settings.json`의 `semantic_models: false`로 끌 수 있습니다. 선택 모델이 없으면 해당 관측은 UNKNOWN이며, 오류 상태는 시작 프로필/진단에 남깁니다.

## 특징의 의미

- `presence_source`: body / face / pose / body+pose / unknown. 몸과 얼굴 수를 더하지 않고 큰 쪽을 사용해 같은 사람 중복을 줄입니다. 정확한 재실 인원 추적은 아닙니다.
- `objects`: 검출한 사물 이름 목록. 빈 목록은 모델이 검출한 사물이 없음, null은 모델 미지원 또는 오래된 관측입니다.
- `posture`: sitting_estimate / standing_estimate / lying_estimate / null. 신뢰할 수 있는 몸통·다리 관절에만 자세 규칙을 적용합니다.
- `motion_now`: 320×240 회색 영상의 평균 절대 밝기 차이 / 255 / 프레임 사이 초. 1을 넘으면 1로 제한합니다. 이동 거리(m/s)가 아니라 **화면 밝기 변화의 초당 비율**입니다. 3초 초과 공백은 연결하지 않습니다.
- `mean_motion_60s`: 최근 구간의 시간 가중 평균. 분석 구간은 설정 가능하며 값 이름과 함께 `analysis_window_seconds`를 확인합니다.
- `motion_change`: 최신 움직임과 직전 유효 움직임의 차이. 양수는 증가, 음수는 감소. 사용자 의도나 집중도를 뜻하지 않습니다.
- `motion_data_age_sec`: 마지막 움직임 관측 이후 시간. UNKNOWN/오래된 관측으로 질문하지 않습니다.
- `sound_kind`: speech / quiet / impulsive / other_sound. 파형의 단순 특성입니다. 문소리·기침 등의 의미를 여기서 추측하지 않습니다.
- `sound_event`, `sound_event_score`, `sound_event_age_sec`: YAMNet 상위 환경음 추정, 점수, 관측 나이. 원본은 약 1초 버퍼로만 유지하며 재생 중/입력 끊김이면 버립니다.
- 기존 VAD, RMS, 무음 지속 시간, 최근 음성 비율도 함께 유지합니다.

앉음 추정은 2D 관절 기하 규칙이므로 카메라 각도에 따라 오차가 있습니다. 감정·집중도·현재 업무의 중요도를 추정하는 값으로 사용하지 않습니다. 관절 원본과 영상/녹음 파일은 자동 저장하지 않습니다.

## 규칙과 개인화

몸/얼굴의 최신 존재 관측과 말소리 관측이 필요합니다. 현재 발화·큰 소리·명시적 작업 활동 등 기존 차단 조건을 유지합니다. 3.0에서는 최신 움직임과 변화량이 없으면 UNKNOWN, 움직임 또는 변화량 절댓값이 기준 이상이면 NO입니다. 이를 통과한 뒤 무음·휴식 전환 등의 기존 YES 조건을 확인합니다.

기본 움직임 상한은 0.15, 변화량 상한은 0.08입니다. 검증된 보편 기준이 아니라 개인화 이전의 시작값입니다.

최적화는 아래 조합 중 하한 < 상한인 2,520개와 현재 설정을 비교합니다. 값 1은 움직임/변화 상한 차단을 해제하여 정규화 전체 범위를 허용합니다.

| 항목 | 탐색 값 |
|---|---|
| 연속 조용한 시간 | 5, 8, 12, 20, 30초 |
| 최근 말소리 비율 | 0.1, 0.2, 0.3 |
| 최근 큰 소리 비율 | 0.1, 0.2, 0.3 |
| 움직임 하한 | 0, 0.02, 0.08 |
| 움직임 상한 | 0.05, 0.15, 0.3, 0.6, 1 |
| 움직임 변화 상한 | 0.02, 0.08, 0.2, 1 |

예: 움직임 0.20일 때 사용자가 자주 YES라고 답했다면 상한 0.15보다 0.30이 나을 수 있습니다. 그러나 **미래 시점의 검증 데이터에서도 개선되어야** 적용 버튼이 활성화됩니다. 앞 70%로 고르고 뒤 30%로 검증하며, 분석창이 겹치는 경계 표본을 제외합니다. 최소 40개·3일과 두 구간의 YES/NO 각각 5개가 필요합니다. 이 하한만 충족했다고 성능을 보장하지 않습니다.

움직임이 작으면 휴식 중일 수도, 집중 중일 수도 있습니다. 움직임만으로 집중도를 확정하지 않습니다. 낮은 움직임에서 실제 사용자 NO가 반복되면 하한 > 0인 조합이 더 나을 수 있습니다. 낮음과 높음에서 NO, 중간에서 YES인 패턴도 범위 규칙으로 비교할 수 있습니다. 사물·자세·음성·시간 이력도 같이 저장하지만 현재 최적화는 이 여섯 숫자만 다룹니다.

수집 모드는 운영 규칙과 별도의 `context_probe_v2` 정책으로 질문합니다. 존재/음성/RMS/움직임의 최신 관측과 연속 조용한 시간(5/8/12초 중 배정), 학습용 최근 음성/큰 소리 비율 확보가 필요합니다. 현재 발화·큰 소리·부재는 차단하지만 낮거나 높은 움직임, 관측된 작업 활동 때문에 질문을 제외하지 않습니다. 운영 규칙의 YES/NO/UNKNOWN은 그대로 `interruptibility_prediction`에, 연구 질문 가능성은 `sampling_prediction`에 저장합니다. 원래 규칙이 NO였는데 사용자가 YES라고 답하는 사례도 수집할 수 있습니다.

배정 ID·확률(조용한 시간 기준의 배정 확률)·정책 버전·질문 간격·움직임 구간을 남깁니다. 모든 생활 상황을 균등하게 무작위로 대표하는 표본은 아닙니다. 질문이 실제 실행되지 않은 상황이나 무응답을 NO로 만들지 않습니다. YES는 ‘질문받았을 때 이야기할 의향’이며 장기적인 유용성 평가와 다릅니다. 작업 중의 실제 알림도 명시적 사용자 YES가 있어야 전달됩니다.

## 실행과 화면 사용

이미 이 노트북의 `runtime/deps`, `runtime/models`에 필요한 모델과 실행 패키지를 설치했습니다. 모델 파일은 `model_manifest.json`의 출처·크기·SHA256으로 다시 설치할 수 있습니다.

```powershell
cd D:\Mind\mindmate
.\venv\Scripts\python.exe -B -m proactive_v1.setup_models
.\proactive_v1\run_laptop.ps1 --preview --trial-reminder --db runtime/laptop-trial.sqlite3
```

1. 메인 화면에서 몸/얼굴 박스, 존재 근거, 움직임·변화량, 사물, 자세, 환경음을 확인합니다.
2. **YES/NO 개인화 · 수집 설정**을 엽니다.
3. **수집 모드 켜기**, 간격 **60**, 반복 시험은 **연속 연구 수집**을 체크한 뒤 **수집 설정 저장**을 누릅니다.
4. 질문이 실제 재생된 다음 ‘네’ 또는 ‘아니요’로 말하거나 실시간 화면의 **YES / NO 버튼**을 누릅니다. 원래 15초 기한까지만 버튼이 활성화됩니다. 저장 기록 화면은 읽기 전용입니다. 일반 대화의 ‘네’는 정답으로 쓰지 않습니다.
5. 간격은 최소 대기입니다. 발화 중·관측 부족이면 더 기다립니다. 수집 모드에서는 NO/무응답 후에도 설정한 수집 간격을 기다립니다. 전달 불명은 자동 반복하지 않습니다. 질문 완료 후 15초 안에 답변을 시작해야 하고, 제때 시작한 발화의 전사는 추가로 최대 15초 기다립니다. 0.5초는 화면 갱신 주기입니다.
6. **최적값 찾기 · 검증 → 검증 결과 적용**. 이전 정책으로 돌아가려면 버전 선택 후 **선택한 버전 복원**. 복원하면 수집은 꺼집니다.
7. 수집을 마치면 체크를 해제하고 저장하거나 실행 창을 닫습니다.

연속 연구 후보는 실제 기억에서 찾은 할 일이 아닙니다. 운영 모드는 연속 수집을 끄고 실제 기억을 사용합니다. 장기기억 후보가 없는데 센서만으로 업무 알림을 만드는 동작은 운영 모드에 추가하지 않았습니다.

## 저장 위치와 코드 수정 위치

자동 저장: `D:\Mind\mindmate\proactive_v1\runtime\laptop-trial.sqlite3`.
JSON은 자동 단일 파일 누적이 아니라 화면의 **전체 JSON 저장 / YES/NO JSONL 저장**으로 `runtime/exports` 아래 새 파일을 만듭니다. 질문 직전 feature_vector, 실제 USER 레이블, 예측, 전달 확인, 정책/장치 프로필이 포함됩니다. 기존 2.0 로그를 변환하거나 지우지 않습니다.

버튼도 동일한 질문 ID와 재생 직전 Feature를 사용합니다. `permission_label`은 YES/NO, `permission_label_source`는 USER, `permission_response_method`는 BUTTON/VOICE/TEXT입니다. 이전 기록의 응답 방식은 UNKNOWN으로 분류하며 임의로 음성 응답이었다고 채우지 않습니다. 버튼을 누른 뒤 늦게 온 음성이나 중복 클릭은 정답을 덮어쓰지 않습니다. DB 저장은 GUI 밖의 작업 스레드에서 처리합니다.

개인화 화면은 유효 표본의 움직임을 고정 구간으로 나누어 YES/NO 개수를 표시합니다: 작음 <0.05, 중간 0.05~0.3, 큼 ≥0.3. 구간 이름은 집중도/행동 레이블이 아닙니다. 특정 구간만 많으면 다른 자연스러운 상황에서도 수집하세요. 임계값이 0..1인 이유는 화면 변화가 정규화된 값이기 때문이며 물리적인 속도(m/s)가 아닙니다.

| 수정하고 싶은 것 | 파일 |
|---|---|
| 몸·사물 검출, 움직임 정규화, 파형 분류 | `perception.py` |
| 자세 기하 규칙, 환경음 모델 | `semantic.py` |
| 장치 입력과 모델 결과 결합 | `laptop_sensors.py`, `laptop.py` |
| 필드 추가 / 시간 기반 특징 | `models.py`, `features.py`, `context.py` |
| 개입 규칙 / 기본 임계값 | `predictor.py`, `config.py`, `settings.json` |
| 최적화 범위 / 검증 게이트 | `calibration.py` |
| 정책·수집 모드·복원 | `personalization.py` |
| 질문·응답·알림 흐름 | `agent.py`, `permission.py` |
| 실시간 화면 / 개인화 화면 | `dashboard.py`, `tuning_panel.py` |

향후 Random Forest/XGBoost에는 사물 multi-hot, 자세 one-hot, 환경음 분류, 움직임·VAD·RMS와 UNKNOWN 표시를 입력으로 만들 수 있습니다. 사용자/날짜 단위 분리와 같은 시간의 유사 표본 누수를 방지한 검증이 필요합니다. 현재는 해당 ML 모델을 학습하거나 성능 수치를 만들지 않았습니다.

## 라즈베리 파이 배포

최종 대상은 **Raspberry Pi 5**입니다. 아래 항목은 배포 준비이며, 실제 Pi 5에서 모델 속도/발열/인식 정확도를 측정한 상태는 아닙니다.

64비트 OS와 Python 버전에 맞는 MediaPipe/LiteRT wheel을 먼저 확인합니다. `requirements-laptop.txt`, `requirements-perception.txt`는 노트북과 공통 의존성 목록이며 Windows DLL이 들어 있는 `runtime/deps`를 Pi로 복사하면 안 됩니다. Pi에서는 별도 가상환경에 OS에 맞게 설치하고 `setup_models`로 모델을 받습니다. LiteRT가 없는 환경에서는 호환되는 `tflite_runtime`으로 환경음만 대체할 수 있습니다.

USB 카메라는 기존 OpenCV CAP_ANY 경계를 재사용합니다. CSI 카메라는 Picamera2 등의 장치 Adapter 연결이 남아 있습니다. 팀원 인식/하드웨어 코드는 수정하지 않았습니다. 화면 없는 장치는 `--preview` 없이 실행하고 DB/내보낸 JSON을 노트북에서 확인합니다.

CPU 부하가 높으면 `camera_interval_seconds`를 0.5~1초로 늘리거나 `semantic_models`를 끕니다. 0.1초 오디오 블록 callback은 복사·큐 삽입만 하고 추론은 읽기 루프에서 수행합니다. 큐 초과·오래된 입력은 버리며 무제한 원본을 쌓지 않습니다. Pi에서의 실제 속도·발열·메모리 사용량은 아직 검증하지 않았습니다.

현재 화면 움직임은 **카메라가 고정되어 있다는 가정**입니다. 로봇 머리/몸이 이동할 때는 모터 상태를 받아 해당 구간에 `camera_available=False`를 보내고 정지 후 새 관측을 시작해야 합니다. 로봇 자체 움직임 보정 알고리즘은 이번 구현에 포함하지 않았습니다. Realtime 음성 질문과 VAD는 여전히 네트워크/API를 사용합니다.

## 논문과의 관계 및 근거

제공한 KAIST 학위논문은 차나래의 2020년 “Hello there! is now a good time to talk?”입니다. 같은 제목의 저자 공개 논문에서는 무작위/움직임 기반 질문, 사용자 응답 수집, 3초 간격 영상 차분을 설명합니다. 질문은 평균 20분, 최소 15분 간격이었습니다. 이번 60초 수집은 사용자가 요청한 짧은 실험 설정이며 논문 설정을 복제한 것이 아닙니다. 사물·자세·YAMNet 특징은 이 프로젝트의 확장입니다.

- [KAIST 학위논문 서지·초록](https://library.kaist.ac.kr/search/detail/view.do?bibCtrlNo=910747&flag=dissertation)
- [저자 공개 논문, 3.1.3–3.1.4절](https://kimauk.github.io/file/paper/IMWUT20_smartspeaker.pdf)
- [MobileNet SSD 구현과 사전학습 모델](https://github.com/chuanqi305/MobileNet-SSD)
- [OpenCV HOG 사람 검출](https://docs.opencv.org/3.4.15/d5/d33/structcv_1_1HOGDescriptor.html)
- [MediaPipe Pose Python 및 Raspberry Pi 예제 안내](https://developers.google.com/edge/mediapipe/solutions/vision/pose_landmarker/python)
- [YAMNet 모델과 입력 형식](https://developers.google.com/edge/mediapipe/solutions/audio/audio_classifier)

## 검증

```powershell
.\venv\Scripts\python.exe -B -m unittest discover -s proactive_v1/tests -v
.\venv\Scripts\python.exe -B -m proactive_v1 --check-devices --duration 3
```

자동 테스트는 장치/API를 Mock으로 처리합니다. 별도로 노트북에서 실제 모델 로딩·빈 영상/무음 추론과 카메라/마이크 입력을 검사했습니다. 이 검사는 실제 사람 자세/환경음의 정확도 평가나 Raspberry Pi 성능 검증을 의미하지 않습니다.


## 2026-10-15: 상체 문맥과 평가 분리 (Feature 4.0 / 파이프라인 3.0)

현재 흐름은 `카메라 → MediaPipe Lite 6개 상체 관절 → 움직임/안정된 상태 → Feature → 규칙 → 허용 질문 → YES/NO → 알림`입니다. 질문 타이밍과 알림 타이밍, 도움 여부는 이후 별도로 평가합니다. 카메라 원본과 관절 좌표는 저장하지 않습니다.

### 상체 움직임은 어떻게 계산하나요?

`pose_context.py`가 양쪽 어깨·팔꿈치·손목 6개 관절을 사용합니다. visibility가 하나라도 0.6 미만이면 UNKNOWN입니다. 좌표의 x에 영상 가로/세로 비율을 곱해 왜곡을 보정합니다. 연속 프레임에서 같은 관절의 이동 거리를 평균하고, 두 프레임 어깨 폭 평균과 실제 경과 초로 나눕니다. 1보다 크면 1로 제한합니다. 예를 들어 0.2는 평균적으로 초당 어깨 폭의 약 20%를 이동했다는 관측입니다. 화면 전체 픽셀 변화량 `motion_now`와 다른 특징입니다.

- 0.08 이하: `upper_body_still` 후보. 0.18 이상: `upper_body_active` 후보.
- 중간 구간에서는 기존 상태를 유지하고 후보가 2초 유지되어야 상태를 확정합니다. 짧은 자세 흔들림을 전환으로 세지 않습니다.
- 관절이 가려지거나 여러 사람이 감지되거나 2초 이상 관측이 끊기면 추적을 초기화합니다. 다음 사람과 이전 사람을 동일인으로 보장하는 얼굴 인식 기능은 없습니다.
- 어깨/팔은 보여도 다리가 안 보이면 상체 움직임은 계산하지만 앉기/서기 자세는 UNKNOWN일 수 있습니다. 자세는 몸통/무릎/발목 관측을 기반으로 한 2D 추정이며 공부·휴식·집중을 뜻하지 않습니다.
- `activity_duration_sec`은 확정된 관측 상태의 지속시간입니다. 카운터만 보존하므로 30분 지속도 전체 영상/30분 프레임을 보관할 필요가 없습니다. 가림/공백 뒤에는 다시 시작합니다.

### 실제 규칙과 화면

기존 사람 존재, 현재 말소리, 큰 소리, 화면 움직임, 최근 대화 차단 규칙을 먼저 지킵니다. 상체 움직임이 0.5 이상이면 기다립니다. 자세 전환 직후 2초 동안 기다립니다. 상체 활동에서 정지 상태로 전환하고 현재 관절 움직임도 0.08 이하이며, 전환 후 2~30초이고 충분히 조용하면 질문할 후보 시점으로 판단합니다. 이 관측은 편한 시점이라는 정답이 아니므로 질문 타이밍 평가가 필요합니다. 상체 특징을 얻지 못하면 기존 저소음 규칙으로 판단할 수 있으며, 화면에는 해당 특징을 UNKNOWN으로 표시합니다. 연구 수집 모드는 다양한 상황을 수집하는 별도 기준을 유지하며 운영 규칙 예측을 별도로 기록합니다.

화면의 카메라 아래 문맥 영역에서 상체 관절 움직임, 활동 상태, 활동 전환, 자세와 자세 전환을 볼 수 있습니다. 수치 0은 관측된 정지이고 UNKNOWN은 관측 실패입니다.

### 평가 버튼 사용 순서

1. 질문을 들으면 기존 실시간 YES/NO 버튼 또는 음성으로 **알림을 받을 허락**을 답합니다.
2. 기록 목록에서 전달 완료된 `ASK_PERMISSION` 행을 선택하고 **선택 기록 평가**를 누릅니다. **질문을 받은 시점**을 YES/NO로 평가하고 저장합니다.
3. 전달 완료된 `INTERVENE` 행은 **알림 시점**과 **내용의 도움 여부**를 각각 평가할 수 있습니다. YES 허락을 했어도 질문 시점은 NO일 수 있습니다.
4. `평가 안 함`은 기존 값을 유지합니다. 평가 창에 저장된 현재 값이 별도로 보입니다. 선택한 차원만 변경하며 다른 창의 다른 차원 평가를 덮지 않습니다.
5. 평가 창의 각 JSONL 저장 버튼으로 해당 차원만 내보낼 수 있습니다. 기존 전체 JSON 저장은 모든 레이블과 두 시점의 Feature를 포함합니다.

`permission_label`, `question_timing_label`, `notification_timing_label`, `helpfulness_label`은 서로 다른 열입니다. 후자의 각 레이블에 `_source`(USER)와 `_rated_at`(UTC 평가 시각)을 붙여 저장합니다. 평가하지 않은 값은 null이며 허락 YES를 타이밍 YES로 복사하지 않습니다. 과거 `timing_label` API는 출력 종류에 맞는 시점 평가로 연결됩니다. 현재 Grid Search의 목표는 여전히 **허락 YES/NO**입니다. 새 시점/도움 레이블로 학습하는 모델은 아직 만들지 않았습니다.

### 최초 판단과 실제 질문 직전 시각

- `timestamp` / `initial_decision_at`: 최초 출력 요청 판단 시각.
- `initial_feature_vector`, `initial_prediction`, `initial_prediction_reason`: 최초 판단의 불변 복사본.
- `pre_playback_at`, `pre_playback_feature_vector`, `pre_playback_prediction`: 오디오를 실제 재생하기 직전의 재검사. 취소되었어도 검사 결과와 `pre_playback_allowed=false`를 남깁니다.
- `playback_started_at`, `delivered_at`: 재생 시작 예약 / 실제 재생 완료 ACK. 받아들이기만 한 출력을 전달 완료라고 저장하지 않습니다.
- 기존 `feature_vector`는 성공적으로 재생 허가한 최신 Feature의 호환용 별칭입니다. 최초 시각과 묶어 학습하지 마세요. 새 임계값 최적화는 `pre_playback_feature_vector`를 직접 사용하고 최초 Feature ≤ 최초 판단 ≤ 직전 Feature ≤ 재검사 ≤ 재생 시작 ≤ 완료 ≤ 응답의 순서를 검사합니다.

기존 DB 행을 다시 쓰거나 옛 기록에 없는 Feature를 채워 넣지 않습니다. 새 Feature 4.0 / `laptop-pose-v4`는 이전 3.0 프로필과 섞어 최적화하지 않으므로 새 기준의 최소 표본을 다시 모아야 합니다. 예전 개인화 설정도 측정 환경이 달라 적용되지 않을 수 있습니다.

### Raspberry Pi 5 설정과 제한

새 라이브러리나 서버는 추가하지 않았습니다. 기존 OpenCV, MediaPipe Pose Landmarker Lite, Python 표준 라이브러리, SQLite, Tk를 사용합니다. `laptop_settings.json`의 `pose_interval_seconds=0.5`는 최대 초당 약 2회 추론 요청이며 실제 FPS 보장이 아닙니다. `pose_dwell_seconds=2.0`은 상태 확정 대기입니다. 카메라 읽기 주기와 별도로 추론을 줄이고, 추론하지 않은 프레임은 관절 관측 시각을 갱신하지 않습니다. Pi에서 느리면 추론 간격을 1초까지 늘릴 수 있습니다. 모델이 설치/실행되지 않으면 UNKNOWN으로 남습니다.

`settings.json`의 `pose_context_enabled`, `upper_body_still_threshold`, `upper_body_block_threshold`, `pose_transition_settle_seconds`로 판단 기준을 조절합니다. 센서 상태 분류의 0.08/0.18은 `pose_context.py`의 기본값이며 Feature 4.0 측정 정의입니다. 기준을 바꾸면 데이터 호환성도 확인해야 합니다. 카메라가 로봇 머리와 함께 움직이면 관절의 화면 좌표도 움직이므로 정지 카메라 가정이 깨집니다. 모터 이동 중에는 camera_available=False를 입력하는 연결이 필요합니다. Pi5 실제 성능·온도·카메라 드라이버·MediaPipe ARM 패키지 호환성은 보드에서 별도 검증해야 합니다. 음성 VAD/응답은 기존 Realtime 네트워크 연결을 그대로 사용합니다.

실행과 테스트:

```powershell
cd D:\Mind\mindmate
.\venv\Scripts\python.exe -B -m proactive_v1 --live --preview --trial-reminder --db runtime/laptop-trial.sqlite3
.\venv\Scripts\python.exe -X utf8 -B -m unittest discover -s proactive_v1/tests -q
```

자동 저장은 `D:\Mind\mindmate\proactive_v1\runtime\laptop-trial.sqlite3`, 화면에서 내보낸 JSON/JSONL은 `proactive_v1/runtime/exports/`입니다. 기존 실행 중인 창은 이전 코드를 유지하므로 종료 후 다시 실행해야 합니다.
