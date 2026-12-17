# MindMate 모바일 앱

[원본 yhs5476/mindmatemobileapp](https://github.com/yhs5476/mindmatemobileapp)에서 통합 작업을 시작한 기준은 [main 32234d6](https://github.com/yhs5476/mindmatemobileapp/tree/32234d6)이다. [jhj-app-update 7bd8ef7](https://github.com/yhs5476/mindmatemobileapp/tree/7bd8ef7)까지 서버 연결, 프로필과 목소리, 일정과 푸시, 캐릭터 생성, 답변 언어 설정이 추가됐다. 이후 작업본의 지침 보관함·PDF 연동, 로봇 편집, 미디어 선택과 [Android 앱](android/README.md)을 포함한다.

## 로컬 웹 실행

Node.js 22.16 이상과 npm이 필요하다. 이 저장소의 Python API와 DB를 별도로 준비한다. 다음 명령은 저장소 루트에서 실행한다.

```sh
cd mobile
npm ci
node -e "require('node:fs').copyFileSync('.env.example','.env.local',require('node:fs').constants.COPYFILE_EXCL)"
npm run dev
```

브라우저에서 [로컬 앱](http://127.0.0.1:3107)을 열고 본인 서버의 계정 ID와 해당 계정의 API 키를 입력한다. 웹에서는 Express가 Python API로 요청을 중계한다. 지원하는 기능은 서버의 API 목록과 계정 권한에 따라 달라진다.

| 서버 전용 환경 변수 | 설정 |
|---|---|
| `MINDMATE_API_URL` | Python API 주소. 기본값은 `http://127.0.0.1:8000`. 외부 서버에는 HTTPS를 사용한다. |
| `HOST`, `PORT` | Express 수신 주소와 포트. 초기값은 루프백과 3107이다. |
| `SESSION_SECRET` | 운영 필수. 암호학적 난수 32바이트 이상을 인코딩해 설정한다. 개발 중 생략하면 재시작할 때 세션이 만료된다. |
| `COOKIE_SECURE` | 운영 HTTPS에서 `true`. 로컬 HTTP 개발 중에는 생략한다. |
| `MINDMATE_COMPANION_CONTRACT` | `v1` 설정 시 서버에서 지원하는 추가 기능을 켠다. |

`.env.local`과 키는 서버에만 둔다. 공개 배포에서 `MINDMATE_PROTOTYPE_AUTOLOGIN`은 꺼 두고 `MOBILE_TEST_USER_ID`, `MOBILE_TEST_API_KEY`는 설정하지 않는다. 운영 시 `npm run build` 후 `NODE_ENV=production` 환경에서 `npm start`로 실행한다. HTTPS 역방향 프록시 뒤에 배치하며, 프런트 정적 파일만 배포하면 인증 중계가 동작하지 않는다.

## 음성 및 미디어

녹음과 사진, 기본 목소리 샘플은 포함하지 않는다. 사용 권한이 있는 기본 목소리의 MP3 파일을 `public/voice-previews/<voice-id>.mp3`에 넣고 다시 빌드하면 해당 항목에 미리 듣기가 표시된다. 파일 이름은 영문 소문자, 숫자, 밑줄, 하이픈만 사용한다. 이 경로는 공개되므로 개인 음성은 두지 않는다. 개인 목소리, 이미지 생성, PDF 업로드에는 서버 권한과 동의가 필요하며 설정에 따라 과금될 수 있다.

## 검사

- `npm run lint`로 TypeScript 형식을 확인하고 `npm run build`로 웹을 빌드한다.
- `npm test`로 모의 API 검사를 실행한다. 일부 검사는 로컬 임시 포트를 사용한다.
- `npm run test:browser`는 Chrome과 Playwright WebKit이 필요하다. 테스트 서버가 3108 포트를 사용하며 기본 음성 두 종류는 가상 재생으로 확인한다.
- `npm run test:live`와 `scripts/live-browser.mjs`는 실제 계정과 서버에 접근한다. 기본 검증에서는 실행하지 않는다.

모바일 전용 설치와 검증은 이 폴더 안에서 진행한다. API 호스트, 세션 키, Android 서명 자료, 데이터와 빌드 산출물은 각 배포 환경에서 관리한다.
