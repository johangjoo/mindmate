FROM python:3.10-slim

# 필요한 패키지 설치 (ARM64 호환성 고려)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# PYTHONPATH 설정하여 app 패키지를 인식하게 함
ENV PYTHONPATH=/workspace

# 포트 개방
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
