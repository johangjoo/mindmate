# 촬영 없는 실제 모델·음성 검증 (2026-10-29 KST)

검증한 기준 코드는 `6ef6567`이며, 시험에서 확인한 OpenCV CPU 경합을 완화하는 변경을
추가했다. 개인 녹화 영상·프레임·DB·상세 로그·음성 파일은 Git 제외 로컬 runtime에만 보관한다.

## 실제 사용한 구성

- NVIDIA RTX 5060 Laptop GPU, Qwen3-VL-4B-Instruct NF4, 기존 로컬 가중치.
- V1: 실제 단일 이미지 worker → HouseholdContext → FutureTaskDetector/공통 정책.
- V2: 실제 세 이미지 worker → VisualIntentLiveService → 같은 Task 정책.
- 실제 OpenCV MobileNet-SSD/얼굴 검출, 실제 시계와 SQLite.
- 실제 Realtime WebSocket 음성 생성, 기본 Realtek 스피커, 실제 출력 시작·drain ACK.
- 실제 서버의 pending Task GET 성공(0건). 서버에 일정을 추가·수정하지 않았다.

카메라·마이크는 열지 않았다. 입력은 보관 영상/공개 사진이며 Task는 별도 사용자 ID와
테스트 DB에 만든 fixture, 음성 입력은 합성된 비발화·작은 소리 관측이다.
실제 마이크/VAD·현재 사용자 행동·후속 대화가 검증됐다는 뜻은 아니다.

## 공개 사진 → 실제 발화

두 사진을 각각 V1/V2에 넣었다. V2에는 같은 사진을 세 시점에 배치했으므로 이 시험은
동일 상태의 지속 판단이며 행동 전환 정확도를 측정하지 않는다.

| 입력 | V1 | V2 | 실제 출력 |
|---|---|---|---|
| 노트북 키보드 사용 | COMPUTER_USE → WORK → WAIT | CONTINUING_ACTIVITY → WAIT | 발화 없음 |
| 소파에 누운 자세 | RESTING → REST → INTERVENE | RESTING → ASK_PERMISSION → DIRECT | 두 버전 모두 DELIVERED |

| 측정 (휴식 사진, 각 1회) | V1 | V2 |
|---|---:|---:|
| 모델 추론 | 3.22초 | 5.23초 |
| 프레임 입력 → 오디오 시작 | 6.17초 | 8.22초 |
| 음성 길이 | 7.05초 | 6.40초 |
| 프레임 입력 → 출력 완료 ACK | 13.23초 | 14.63초 |

음성은 허락 질문 없이 테스트 Task를 읽었으며 오류 이벤트 없이 출력 버퍼 완료까지
확인했다. ACK는 사람이 실제로 들었다는 주관적 확인이나 마이크를 이용한 음향 측정은 아니다.

**사진 전용 시험에서는 테스트 객체의 동일 프레임 감지 시간만 무한대로 설정했다.**
동일 사진을 계속 제공하면 정상적인 카메라 정지 보호가 작동하기 때문이다.
모델 관측 유효기간, Task 최신성, 실제 재생 직전 검사, 사람 수 조건은 유지했다.
운영 코드의 정지 보호 설정은 변경하지 않았다.

사진 출처(원본/thumbnail 다운로드, 모델 입력 시 해상도 축소; 저장소에 이미지 미포함):

- Amin, [Man-relaxing.jpg](https://commons.wikimedia.org/wiki/File:Man-relaxing.jpg), [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- Shixart1985, [Woman sitting in her workspace and typing on laptop.jpg](https://commons.wikimedia.org/wiki/File:Woman_sitting_in_her_workspace_and_typing_on_laptop.jpg), [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/).

## 연속 녹화 영상과 CPU 경합 비교

보관된 휴대폰 사용·바닥 휴식·스트레칭 구간을 timestamp 간격대로 재생했다.
V1은 현재 프레임, V2는 T−10/T−5/T를 추론하고, 추론 중에도 이후 영상 프레임과
실제 사람 검출을 계속 공급했다. **카메라 정지 감지와 장면 변경 차단은 기본값 그대로다.**
비발화/소리 관측과 Task만 fixture다. 각 조건은 같은 세 구간을 순서대로 한 번씩 실행했다.
영상은 약 8fps로 공급했으므로 기기/운영 센서 주기에 따른 일반 성능으로 확대 해석하지 않는다.

이 PC에서 OpenCV의 기본 병렬 수는 24였다. 같은 영상에서 1로 제한한 비교 결과:

| 버전·장면 | 기본 24개: 관측 나이/결과 | 1개: 관측 나이/결과 |
|---|---|---|
| V1 휴대폰 (첫 추론) | 16.86초 / 만료·대기 | 12.70초 / 만료·대기 |
| V1 바닥 휴식 | 8.70초 / UNKNOWN·대기 | 6.82초 / UNKNOWN·대기 |
| V1 스트레칭 | 6.48초 / UNKNOWN·대기 | 6.37초 / UNKNOWN·대기 |
| V2 휴대폰 (첫 추론) | 17.01초 / 대기 | 14.31초 / 대기 |
| V2 바닥 휴식 | 13.90초 / 최신성 조건으로 보류 | 7.58초 / INTERVENE |
| V2 스트레칭 | 8.75초 / 장면 변경으로 보류 | 7.72초 / 장면 변경으로 보류 |

연속 영상 비교의 출력 어댑터는 분석 전용으로 발화를 전송하지 않았다. 이 표의
INTERVENE는 후보 선택까지 성공한 결과이며 스피커 성공은 위 사진 시험에서 별도로 확인했다.
V1은 바닥에 앉은 휴식을 REST로 인정하는 규칙이 없으므로 UNKNOWN이 현재 명세에 맞다.

CPU 검출과 추론의 경합을 줄이기 위해 공통 `ProactiveService.start()`에서 센서/추론
thread 시작 전에 `cv2.setNumThreads(1)`을 적용한다. V1/V2가 이 시작 경로를 공유한다.
이 설정은 앱 프로세스 전체의 OpenCV 내부 병렬성에 적용되며, 센서 thread 자체나 GPU
모델 설정은 바꾸지 않는다. 한 장의 CPU 검출만 측정하면 24개 때보다 느릴 수 있다.
장면 임계값이나 10초 유효기간을 늘려 오래된 모델 판단을 허용하지 않았다.

## 별도 확인과 남은 범위

- 보관 사진 10세트 × V1/V2의 실제 GPU 추론도 수행했다. JSON 파싱 오류는 없었고
  V2는 휴대폰 사용 3건·집안일 2건에서 WAIT였다. 반복 정지 입력은 카메라 보호로 차단됐다.
  전체 시험의 GPU 호출 수는 36회이며, 이 수를 정확도 평가 표본 수로 해석하지 않는다.
- V2는 일부 스트레칭 뒤 자세를 휴식/전환으로 해석했다. 사람이 확정한 독립 정답이
  없으므로 실제 개입 의향 정확도나 오개입률을 주장하지 않는다.
- 거울이 있는 보관 휴식 영상에서 사람 검출 수가 1/2로 변했다. 복수 검출 시 보류한다.
- 첫 추론은 스레드 제한 후에도 10초를 넘었다. 실제 호스트는 다음 관측을 다시 평가하지만,
  첫 장면에서 즉시 발화하거나 모든 휴식에서 발화한다고 보장하지 않는다.
- 움직임이 큰 장면, 저조도, 장시간 사용, 실제 마이크/VAD와 사용자 후속 음성 대화는 미검증이다.
- 변경 후 전체 자동 회귀: **377 passed, 1 skipped, 55 subtests passed**. GUI 환경 검사 한 건이 생략됐다.

로컬 상세 기록은 `proactive_v1/runtime/replay_validation_20261029/`에 있다.
`public-voice/v1-sofa.wav`, `public-voice/v2-sofa.wav`가 실제 생성·출력한 음성이다.
