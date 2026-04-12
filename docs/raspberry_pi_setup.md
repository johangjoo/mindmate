Raspberry Pi 시연 적용 순서

1. GitHub에서 최신 JHJ 브랜치 받기
- git pull origin JHJ

2. 프로젝트 루트에서 .env 파일 만들기
- .env.example 를 .env 로 복사

3. .env에서 확인할 값
- OPENAI_API_KEY: 실제 OpenAI API 키 입력
- MINDMATE_PROFILE=pi
- MINDMATE_SERVER_URL=https://mindmate.brewertranslator.cloud
- MINDMATE_USER_ID=69d5d351a389fe4f0270f577

4. 의존성 설치
- python -m pip install -r requirements.txt

5. 실행
- python src/main.py

설명
- wakeword가 감지되면 Realtime 세션이 열립니다.
- 사용자가 말하면 전사 완료 시 원문이 자동으로 서버에 저장됩니다.
- 저장 대상은 user_id 69d5d351a389fe4f0270f577 에 연결된 interactions 입니다.
- 서버 주소는 https://mindmate.brewertranslator.cloud 입니다.

확인 방법
- Swagger: https://mindmate.brewertranslator.cloud/docs
- 특정 사용자 원문 조회:
  GET /users/69d5d351a389fe4f0270f577/interactions
