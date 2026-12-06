# V3.5 여가 중 음성 알림

V3.5는 시간순으로 촬영한 이미지 세 장을 보고 짧은 음성 알림을 전달하기 좋은 시점인지 판단합니다. 게임, 오락 목적의 TV 시청, 가벼운 휴대폰 사용은 몰입해서 즐기는 동안에도 `CASUAL`로 분류하도록 요청합니다. 강의를 보며 필기하는 등 업무·학습을 이어가는 모습은 `FOCUSED`, 얼굴이나 기기만 보여 활동을 식별하기 어려운 장면은 `UNKNOWN`으로 분류합니다.

촬영 시각과 이미지 세 장은 `user` 메시지로 전달됩니다. `system` 메시지에는 영어 지시문과 한국어 질문이 들어갑니다. [모델에 전달되는 프롬프트 원문](prompt.txt) · [한국어 번역 전문](prompt.ko.md)

## 실행

`run.py`는 이 저장소의 웹·GUI·기기·GPU 서버 구현을 `score_v3_5` 정책으로 실행합니다. 프로젝트 Python 환경을 활성화한 뒤 저장소 루트에서 아래 명령을 사용하세요. `v3.5` 폴더 안에서는 `python run.py web`처럼 실행할 수 있습니다.

| 실행 위치와 용도 | 저장소 루트에서 실행하는 명령 |
|---|---|
| GPU PC에서 브라우저로 카메라·점수 확인 | `python v3.5/run.py web` |
| 원격 추론을 제공할 GPU PC | `python v3.5/run.py server` |
| 원격 GPU에 연결하는 데스크톱 GUI | `python v3.5/run.py gui` |
| 실제 일정을 음성으로 알리는 기기 | `python v3.5/run.py device --proactive-level medium` |

웹 테스트는 같은 PC의 모델 워커를 사용합니다. 원격 GPU 서버는 CUDA·Qwen이 설치된 Python으로 실행하거나 `--python`으로 해당 실행 파일을 지정하세요. 다른 기기에서 GPU에 연결하려면 서버를 `--host 0.0.0.0`으로 실행하고, 클라이언트의 `MINDMATE_VLM_SERVER_URL`을 GPU PC 주소로 지정하세요. 양쪽에서 같은 `MINDMATE_VLM_SERVER_TOKEN`을 사용합니다. [카메라·모델 실행 환경](../proactive_v3/README.md) · [기기 설정과 인증](../proactive_v2/DEVICE.md)

V3와 V3.5는 같은 일곱 필드와 점수 기준을 사용합니다. `CASUAL`인 관측이 저·중·고 강도별 임계값(각각 0.85·0.70·0.55) 이상이면 장면상 알림 후보가 됩니다. 실제 기기는 전달할 일정과 재실·사용자 발화·방해금지·쿨다운 등 재생 조건도 확인합니다. 같은 환경에서 V3를 비교하려면 저장소 루트에서 `python -m proactive_v3.web --policy score_v3`를 실행하세요.

## 공개 사진으로 비교한 결과

Qwen3-VL-4B-Instruct(NF4)에 공개 사진 다섯 장을 넣어 V3와 V3.5를 비교했다. 사진마다 같은 이미지를 T−10초, T−5초, T에 반복했다. 최장변 640px, 최대 생성 160토큰, 샘플링 해제 조건에서 얻은 모델 점수와 중간 강도(0.70)의 장면 판정이다.

| 장면 | V3 | V3.5 | 사진 출처 |
|---|---|---|---|
| 게임패드로 플레이 | 0.20 · FOCUSED · 보류 | 0.80 · CASUAL · 후보 | [Shixart1985, Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Enjoying_a_gaming_session_at_home_with_popcorn_and_a_controller_in_hand_during_a_cozy_evening.jpg) |
| 리모컨을 들고 TV 시청 | 0.70 · CASUAL · 후보 | 0.80 · CASUAL · 후보 | [Shixart1985, Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Person_watches_TV_while_holding_a_remote_control.jpg) |
| 휴대폰 뉴스 목록 보기 | 0.30 · FOCUSED · 보류 | 0.80 · CASUAL · 후보 | [Japanexperterna.se, Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Scrolling_on_phone.jpg) |
| 노트북에서 타이핑 | 0.20 · FOCUSED · 보류 | 0.70 · FOCUSED · 보류 | [Shixart1985, Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Woman_sitting_in_her_workspace_and_typing_on_laptop.jpg) |
| 소파에서 휴식 | 0.70 · CASUAL · 후보 | 0.80 · CASUAL · 후보 | [Amin, Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Man-relaxing.jpg) |

V3.5는 세 여가 장면과 소파 휴식에 모두 `ASK_PERMISSION`을 제안했다. 타이핑은 점수가 중간 강도 기준에 닿았어도 `FOCUSED`여서 보류됐다. 휴대폰 사진에서는 모델이 현재 행동을 `finger tapping screen steadily`라고 표현했지만 정지 사진으로 탭의 속도는 확인할 수 없다. 이 비교는 장면당 한 예시이며, 실제 영상에서의 인식률이나 음성 전달 성공률은 측정하지 않았다.
