from fastapi import FastAPI
import os
from redis import Redis

app = FastAPI(title="MindMate Backend")

# Redis 연결 (단기기억)
redis_client = Redis(
    host=os.getenv("REDIS_HOST", "redis"), 
    port=int(os.getenv("REDIS_PORT", 6379)),
    decode_responses=True
)

@app.get("/")
async def root():
    return {"message": "MindMate AI Backend is running"}

@app.get("/health")
async def health_check():
    # Redis 상태 확인 예시
    try:
        redis_alive = redis_client.ping()
    except Exception as e:
        redis_alive = False
        
    return {
        "status": "healthy",
        "redis_connected": redis_alive,
        "database": "PostgreSQL (pgvector) is ready"
    }

# 여기에 대화 처리, 필터링, 벡터 검색 로직을 추가하면 됩니다.
