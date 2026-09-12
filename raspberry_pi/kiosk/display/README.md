# Mindmate 터치 디스플레이 앱 (`display/`)

라즈베리파이 터치스크린에 상시 띄우는 **캐릭터 화면 앱**입니다.
빌드 도구·프레임워크 없이 정적 HTML/CSS/JS로만 되어 있어, 라즈베리파이의
Chromium 으로 바로 띄웁니다.

- 캐릭터가 화면 가운데에 떠서 살짝 움직임(bob) + 눈 깜빡임
- 터치로 캐릭터 전환 (하단 선택 바)
- 상단에 캐릭터 이름 + 상태(대기 중 / 말하는 중)
- 애니메이션은 **스프라이트 상태전환** 방식: `idle / blink / talk1 / talk2` 이미지를
  교체해서 표현 (진짜 아트로 바꾸기 쉬움)

> 지금 단계는 **화면 앱 단독 완성**이 목표입니다. 음성 클라이언트(마이크/Realtime)와의
> 실시간 연동은 아직 안 붙어 있고, 대신 붙이기만 하면 되도록 상태 API(`window.MindmateUI`)를
> 미리 열어 뒀습니다. (아래 "음성 클라이언트 연동" 참고)

## 폴더 구조

```
display/
├── index.html            # 화면 구조
├── style.css             # 800x480 터치스크린 기준 스타일
├── app.js                # 스프라이트 상태전환 + 캐릭터 전환 로직
├── characters.js         # 캐릭터 목록/스프라이트 경로 (자동 생성, 직접 편집 가능)
├── assets/characters/<id>/{idle,blink,talk1,talk2}.svg   # 스프라이트(임시 플레이스홀더)
└── tools/gen_placeholder_sprites.py   # 임시 스프라이트 + characters.js 생성기
```

## 실행

### PC(개발 확인)

```bash
python -m http.server 8080 --directory raspberry_pi/kiosk/display
```

그다음 브라우저에서 `http://localhost:8080` 접속.
(파일을 직접 열어도 됩니다. `characters.js` 를 fetch 없이 `<script>` 로 읽기 때문에
`file:///.../raspberry_pi/kiosk/display/index.html` 로도 동작합니다.)

### 라즈베리파이(전체화면)

```bash
bash raspberry_pi/kiosk/chromium_kiosk.sh
```

부팅 자동실행(데스크톱 자동로그인 + 음성 서비스 + 화면 동시 실행)은
상위 폴더의 `raspberry_pi/kiosk/README.md` 와 `install_autostart.sh` 에서 처리합니다.
커서 숨김은 이 앱 CSS(`cursor: none`)에서 이미 처리됩니다.

## 캐릭터 추가 / 진짜 아트로 교체

임시 스프라이트는 파이썬 생성기로 만든 SVG입니다. 실제 아트로 바꾸려면:

1. `assets/characters/<id>/` 에 `idle / blink / talk1 / talk2` 이미지를 넣습니다.
   (PNG 도 됩니다. 정사각형에 가까운 비율 권장)
2. `characters.js` 의 해당 캐릭터 `sprites` 경로를 실제 파일명으로 맞춥니다.

캐릭터를 새로 추가할 때는 `characters.js` 의 `characters` 배열에 항목을 추가하거나,
`tools/gen_placeholder_sprites.py` 의 `CHARACTERS` 목록을 수정하고 다시 실행하면 됩니다:

```bash
python raspberry_pi/kiosk/display/tools/gen_placeholder_sprites.py
```

`talk` 프레임은 2장 이상 배열로 넣으면 순서대로 번갈아 재생됩니다.

## 음성 클라이언트 연동 (다음 단계)

앱은 아래 전역 API를 제공합니다. 나중에 음성 클라이언트(`src/`)에 로컬 WebSocket
서버를 붙여 이 함수들만 호출하면 실시간 반응이 완성됩니다.

```js
window.MindmateUI.setSpeaking(true|false);      // 말하기 애니메이션 on/off
window.MindmateUI.setStatus("듣는 중");          // 상태 텍스트 교체
window.MindmateUI.selectCharacterById("mint");  // 캐릭터 전환
window.MindmateUI.getState();                   // { mode, characterId }
```

`index.html` 의 "말하기 미리보기 (임시)" 버튼은 음성 연동 전 확인용이며,
연동 후 삭제하면 됩니다.
