# Android 앱 빌드

앱 버전은 2.5.0(8)이고 최소 Android 10(API 29)이다. WebView에 모바일 화면을 번들하고 Java 브리지가 HTTPS로 Python API에 직접 연결한다. 웹용 Express 주소를 입력하면 인증 경로가 맞지 않는다.

## 준비

- Windows에서 PowerShell 7.2 이상(`pwsh`), Node.js 22.16 이상, npm을 준비한다.
- JDK 17 이상과 Android SDK Platform 35, Build-Tools 35.0.1을 설치한다.
- `JAVA_HOME`과 `ANDROID_HOME`을 지정한다. 미지정 시 Android Studio 기본 JBR과 사용자 프로필의 기본 SDK를 찾는다.

## 빌드

`mobile`에서 실행한다. 예시 호스트를 본인 서버의 HTTPS 주소로 바꾼다. 경로와 API 키는 주소에 넣지 않는다.

```powershell
npm ci
pwsh -File ./android/build.ps1 -OutputDirectory "$HOME/MindMateBuild" -ApiOrigin "https://api.example.org"
```

결과는 출력 폴더의 `MindMate.apk`이다. 지정한 주소는 APK에 공개되며 앱에서 `/users/`를 덧붙인다. 생성한 Java 설정과 중간 파일도 출력 폴더에 남는다. 서버를 바꿀 때는 다시 빌드한다.

첫 빌드에서 전용 서명키와 Windows 사용자별 DPAPI 암호 레코드를 `%LOCALAPPDATA%/MindMatePublic/AndroidSigning`에 생성한다. 이후 같은 앱을 업데이트하려면 서명키를 유지해야 한다. 저장소에 키나 암호 파일을 복사하지 않는다. 기존 배포본과 서명이 다르면 같은 패키지로 덮어쓸 수 없다.

## 검증

`node --import tsx --test "android/web/*.test.ts"`로 브리지 요청 경로·미디어·녹음 처리를 검사한다. 실제 기기에서는 본인 계정으로 연결한 뒤 파일 선택, 권한 허용·거부, 녹음과 재실행을 별도 확인한다. 웹용 서비스 워커 및 푸시는 Android 네이티브 푸시와 별개다.
