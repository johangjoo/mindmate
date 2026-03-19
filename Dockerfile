# 리눅스 환경(Windows Docker/라즈베리파이) 호환 베이스 이미지
FROM python:3.12.10-slim

# 작업 디렉토리 설정
WORKDIR /app

# 시스템 의존성 설치 (PostgreSQL 연결용 라이브러리 등)
RUN apt-get update && apt-get install -y \
    libpq-dev \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# 파이썬 의존성 설치
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 애플리케이션 코드 복사 (전체 디렉토리가 아닌 app 폴더 위주)
COPY ./app /app/app

# 환경 변수 설정
ENV PYTHONPATH=/app

# FastAPI 실행 (Uvicorn)
# 0.0.0.0으로 열어야 컨테이너 외부 및 라즈베리파이 외부에서 접속 가능
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
