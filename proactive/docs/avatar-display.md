# 작은 디스플레이용 얼굴 화면

실행: `python D:\Mind\mindmate\proactive\run.py --avatar`

2026-09-12 변경: 상반신 대신 얼굴을 크게 표시하고, 과한 밝기를 줄였습니다.
현재 설치 방향에서 반대로 보이던 좌우 목표는 `mirror_x: true`로 보정합니다.
이 보정은 아바타를 움직이는 목표 좌표에만 적용됩니다. 사용자 주시 판정의 홍채·얼굴 방향 특징은 뒤집지 않습니다.

5인치는 물리적 크기이며 실제 픽셀 해상도를 의미하지 않습니다.
PC 기본 창을 가로형 800×480으로 설정했고, 세로형·작은 창에도 구도를 조절합니다.
실제 Pi 디스플레이 해상도나 Pi 성능을 확인한 결과는 아닙니다.

## 설정 위치

`config/avatar.json`에서 수정 후 재실행합니다.

| 설정 | 의미 |
|---|---|
| `coordinates.mirror_x` | 아바타가 따라보는 좌우 방향 반전 |
| `renderer.camera_distance` | 얼굴 거리. 작을수록 크게 보임. 현재 0.62 |
| `renderer.face_center_offset` | 두 눈 기준 화면 중심의 높이. 현재 0.04 |
| `renderer.exposure` | 노출. 현재 0.85 |
| `renderer.ambient_intensity` | 얼굴 전체를 채우는 부드러운 빛 |
| `renderer.key_intensity` | 한쪽에서 이목구비의 음영을 만드는 주 조명 |
| `renderer.rim_intensity` | 머리카락 가장자리의 보조 조명 |
| `renderer.skin_color`, `skin_shade` | 피부 밝은 면과 음영 색 |
| `renderer.hair_color`, `hair_shade` | 머리카락 색조와 음영 |
| `renderer.rest_smile` | 대기 중의 작은 미소. 현재 0.08 |
| `renderer.hidden_material_patterns` | 얼굴 모드에서 숨길 몸·의상 재질 이름 패턴 |
| `renderer.window_width`, `window_height` | PC 창 크기 |
| `renderer.pixel_ratio` | 화면 픽셀 배율. 현재 1.0 |

모델 파일은 그대로이며 재질·조명·화면 구도만 실행 중 적용합니다.
모델을 교체하면 몸·의상의 재질 이름이 달라질 수 있으므로 `hidden_material_patterns`도 확인해야 합니다.
구도와 좌우 설정을 변경했으므로 기존 보정은 자동으로 적용되지 않습니다.
실제 배치에서 아바타의 눈을 바라보며 **시선 맞추기**를 다시 실행하세요.

## 수정한 코드

- `avatar_view/appearance.js`: 조명, 재질 표현, 얼굴 거리
- `avatar_view/avatar.js`: 실제 눈 높이 기준의 렌더링 카메라와 표정 적용
- `avatar_view/style.css`: 작은 화면용 배경·버튼·상태 표시
- `app/avatar/coordinates.py`: 기존 좌표 변환에 설정의 좌우 반전 적용

## 실행할 때 VPN 광고 페이지가 열리는 경우

아바타 전용 Edge 프로필에서 Urban VPN Proxy 확장 기능과 해당 확장 기능의
설치 안내 페이지 방문 기록이 확인되었습니다. 새 프로필을 만드는 실행 방식에서
확장 기능이 함께 설치되면서 광고 페이지가 열릴 수 있습니다.
`app/avatar/window.py`는 `--disable-extensions`로 아바타 창의 확장 기능을 끕니다.
수정 전부터 실행 중인 아바타는 종료한 뒤 다시 실행해야 적용됩니다.

## 검증 범위

- Python 회귀 테스트 40개 통과.
- Edge의 실제 WebGL/VRM 렌더러와 합성 WebSocket 입력으로 검증.
- 800×480, 480×800, 480×320 화면의 스크롤 넘침·버튼 잘림 없음.
- 좌우 목표의 고개·눈 회전 부호, 눈 회전 제한, 입력 중단 시 기본 자세 복귀 통과.
- 실제 카메라 앞에서 사용자가 움직이는 방향을 체감 평가하거나 Pi 실기기에서 측정한 것은 아님.
- 렌더링 캡처는 원본 카메라 영상이나 사용자 얼굴을 포함하지 않음.

![800×480 얼굴 화면](images/avatar-face-800x480.png)
