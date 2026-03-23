from fastapi import FastAPI, BackgroundTasks, HTTPException
from pydantic import BaseModel, Field
from datetime import datetime
from typing import List, Optional
import redis
import motor.motor_asyncio
import uuid
import os
from dotenv import load_dotenv

# .env 파일 로드 (개발 환경용)
load_dotenv()

app = FastAPI(title="MindMate AI Backend")

# DB 연결 설정
REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")

REDIS_CLIENT = redis.Redis(host=REDIS_HOST, port=6379, db=0, decode_responses=True)
MONGO_CLIENT = motor.motor_asyncio.AsyncIOMotorClient(MONGO_URI)
db = MONGO_CLIENT.mindmate

# 단기기억(STM) 설정
STM_MAX_PAIRS = 10
STM_TTL = 3600  # 1시간

# MongoDB 장기기억 스키마 (LTM)
class LongTermMemory(BaseModel):
    memory_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    category: str  # profile, preference, schedule 등
    content: str
    keywords: List[str]
    embedding: List[float] = [] # 벡터 검색용 (OpenAI 등 활용 가능)
    created_at: datetime = Field(default_factory=datetime.utcnow)

class ChatRequest(BaseModel):
    user_id: str
    message: str

# LTM 추출 로직 (Background Task)
async def extract_and_store_ltm(user_id: str, chat_history: List[str]):
    """
    LLM을 호출하여 대화 전사문(chat_history)에서 핵심 정보를 추출하고 
    MongoDB에 저장하는 로직의 자리표시자입니다.
    """
    print(f"[LTM] Processing memories for user: {user_id}...")
    
    # 예시: LLM 분석 후 결과라고 가정
    # dummy_memory = LongTermMemory(
    #     user_id=user_id,
    #     category="preference",
    #     content="사용자는 강아지보다 고양이를 더 좋아한다고 말함",
    #     keywords=["고양이", "반려동물", "선호도"],
    #     embedding=[0.1, 0.2, 0.3] # 실제 구현 시 임베딩 생성 필요
    # )
    # await db.memories.insert_one(dummy_memory.dict())
    
    # 실제로는 LLM API(OpenAI 등)를 호출하여 대화 내용을 분석하는 코드가 들어갑니다.
    pass

@app.post("/chat")
async def chat(request: ChatRequest, background_tasks: BackgroundTasks):
    user_id = request.user_id
    user_msg = request.message

    # 1. STM 조회 (Redis에서 최근 대화 맥락 가져오기)
    stm_key = f"stm:{user_id}"
    context = REDIS_CLIENT.lrange(stm_key, 0, -1)

    # 2. LTM 검색 (Hybrid Search 전략 - 구현 필요)
    # MongoDB에서 embedding이나 keywords를 기반으로 과거 기억을 조회하여 
    # AI의 답변 생성 프롬프트에 활용할 수 있습니다.
    
    # 3. 답변 생성 (여기서는 Mock 응답으로 대체)
    # 실제 구현 시 OpenAI API 등을 활용하여 context와 함께 질문을 던집니다.
    ai_response = f"네, 기억하고 있어요! '{user_msg}'라고 하셨죠? 저는 당신의 곁에 항상 있을게요." 

    # 4. STM 갱신
    # 새로운 사용자 메시지와 AI의 답변을 저장
    REDIS_CLIENT.rpush(stm_key, f"User: {user_msg}", f"AI: {ai_response}")
    
    # 최근 10개(STM_MAX_PAIRS * 2)의 대화 쌍만 유지하도록 리스트 크기 조절
    REDIS_CLIENT.ltrim(stm_key, -(STM_MAX_PAIRS * 2), -1)
    
    # TTL 설정 (일정 시간 활동 없으면 자동 휘발)
    REDIS_CLIENT.expire(stm_key, STM_TTL)

    # 5. LTM 추출 백그라운드 작업 예약
    # 대화가 끝난 후 비동기로 요약 및 저장 수행
    full_history_for_ltm = REDIS_CLIENT.lrange(stm_key, 0, -1)
    background_tasks.add_task(extract_and_store_ltm, user_id, full_history_for_ltm)

    return {
        "user_id": user_id,
        "response": ai_response,
        "context_count": len(full_history_for_ltm) // 2
    }

@app.get("/health")
async def health_check():
    return {"status": "ok"}
