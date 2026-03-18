# Python 환경 이미지
FROM python:3.11-slim

# 필요한 패키지 설치
RUN apt-get update && apt-get install -y sqlite3 && rm -rf /var/lib/apt/lists/*

# 앱 디렉토리 설정
WORKDIR /app

# 현재 경로의 모든 파일을 복사 (mindmate.db 포함)
COPY . /app

# 기본 명령어 (터미널 대기)
CMD ["python3"]
