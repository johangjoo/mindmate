import logging
from fastapi import FastAPI, BackgroundTasks, HTTPException
from pydantic import BaseModel
from typing import List, Optional, Dict
import os
import json
from google import genai
from .memory_manager import MemoryManager
from dotenv import load_dotenv

# 로깅 설정
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger(__name__)

load_dotenv()

app = FastAPI(title="MindMate AI Companion Server")
memory = MemoryManager("memory.json")

# Gemini 설정 및 검증
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
if not GOOGLE_API_KEY:
    logger.error("GOOGLE_API_KEY is not set. Please check your .env file.")

client = genai.Client(api_key=GOOGLE_API_KEY)
MODEL_ID = "gemini-2.0-flash"

class UserProfile(BaseModel):
    name: str
    age: int
    job: str
    persona: str

class ChatRequest(BaseModel):
    message: str

async def process_chat_history_background(raw_text: str):
    """
    LLM을 통해 대화 내용을 요약하고 할 일을 추출하여 JSON을 업데이트합니다.
    """
    prompt = f"""
    아래 대화 내용을 분석해서 1) 핵심 요약(한 문장)과 2) 추출된 할 일(리스트)을 JSON 형식으로 응답해줘.
    JSON 형식 예시: {{"summary": "...", "tasks": ["...", "..."]}}

    대화 내용:
    {raw_text}
    """
    try:
        response = client.models.generate_content(model=MODEL_ID, contents=prompt)
        response_text = response.text.strip()
        
        # Markdown 코드 블록 제거
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1].split("```")[0].strip()
        
        analysis = json.loads(response_text)
        summary = analysis.get("summary", "대화 요약 없음")
        tasks = analysis.get("tasks", [])
        
        memory.add_chat_record(raw_text, summary, tasks)
        logger.info(f"Memory updated: {summary}")
    except json.JSONDecodeError as je:
        logger.error(f"JSON Parsing Error: {je} | Raw: {response_text}")
    except Exception as e:
        logger.error(f"Background Processing Error: {e}")

@app.post("/initialize")
async def initialize_user(profile: UserProfile):
    """
    사용자 프로필을 초기 저장합니다.
    """
    memory.initialize_user(profile.model_dump())
    logger.info(f"User initialized: {profile.name}")
    return {"status": "initialized", "profile": profile}

@app.post("/chat")
async def chat(request: ChatRequest, background_tasks: BackgroundTasks):
    """
    사용자의 메시지에 맞춰 AI의 답변을 생성합니다.
    """
    user_profile = memory.get_user_profile()
    if not user_profile:
        raise HTTPException(status_code=400, detail="User profile not initialized. Call /initialize first.")
    
    last_summary = memory.get_last_summary()
    
    # AI 답변 생성을 위한 프롬프트 구성
    system_instruction = f"""
    당신은 사용자의 AI 반려 로봇입니다. 
    사용자 정보: 나이 {user_profile.get('age')}, 직업 {user_profile.get('job')}.
    당신의 페르소나: {user_profile.get('persona')}.
    이전 대화 요약: {last_summary if last_summary else "첫 대화입니다."}
    
    사용자의 요청에 위 페르소나를 유지하며 다정하게 응답하세요.
    """
    
    try:
        # 답변 생성
        response = client.models.generate_content(
            model=MODEL_ID, 
            contents=[system_instruction, f"User: {request.message}"]
        )
        ai_response = response.text
        
        # 백그라운드에서 분석 및 저장 진행
        background_tasks.add_task(process_chat_history_background, f"User: {request.message}\nAI: {ai_response}")
        
        return {
            "response": ai_response,
            "persona": user_profile.get('persona')
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"LLM Error: {str(e)}")

@app.get("/health")
async def health():
    return {"status": "ok"}
