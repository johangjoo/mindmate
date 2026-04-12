import logging
import asyncio
from fastapi import FastAPI, BackgroundTasks, HTTPException
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
import os
import json
from datetime import datetime
from google import genai
from .memory_manager import get_memory_manager
from .classifier import classifier_router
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
app.include_router(classifier_router)
memory = get_memory_manager()

# Gemini 설정 및 검증
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")
if not GOOGLE_API_KEY:
    logger.error("GOOGLE_API_KEY is not set. Please check your .env file.")

client = genai.Client(api_key=GOOGLE_API_KEY)
MODEL_ID = "gemini-flash-latest"

class UserProfile(BaseModel):
    name: str
    age: int
    job: str
    persona: str

class ChatRequest(BaseModel):
    user_name: str
    message: str
    session_id: Optional[str] = None

async def process_chat_history_background(user_name: str, raw_text: str, session_id: str):
    """
    LLM을 통해 대화 내용을 요약하고 할 일을 추출하여 JSON을 업데이트합니다.
    세션 ID를 포함하여 대화의 연속성을 관리합니다.
    """
    prompt = f"""
    아래 대화 내용을 분석해서 1) 핵심 요약(한 문장)과 2) 구체적인 할 일(To-do 리스트)을 JSON 형식으로 응답해줘.
    
    [지침]
    - 'summary': 대화의 핵심 의도와 결과를 한 문장으로 요약해.
    - 'tasks': 사용자가 실제로 수행해야 할 구체적인 일정, 약속, 구매 목록, 학습 목표 등 'To-do' 성격의 항목만 추출해. 
    - 단순한 감정적 조언이나 격려(예: '자신을 사랑하기', '푹 쉬기', '기운 내기')는 'tasks'에 포함하지 마.
    
    JSON 형식 예시: {{"summary": "...", "tasks": ["...", "..."]}}

    대화 내용:
    {raw_text}
    """
    
    max_retries = 3
    retry_delay = 2
    start_time = asyncio.get_event_loop().time()
    
    for attempt in range(max_retries):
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
            
            # 메타데이터 구성
            end_time = asyncio.get_event_loop().time()
            metadata = {
                "model": MODEL_ID,
                "analysis_time_sec": round(end_time - start_time, 2),
                "timestamp": datetime.now().isoformat()
            }
            
            await memory.add_chat_record(user_name, raw_text, summary, tasks, metadata, session_id)
            logger.info(f"Memory updated for {user_name} (Session: {session_id}): {summary}")
            return
            
        except Exception as e:
            error_msg = str(e)
            if "503" in error_msg or "UNAVAILABLE" in error_msg or "429" in error_msg:
                logger.warning(f"Retry {attempt + 1}/{max_retries} for {user_name} due to API congestion: {error_msg}")
                if attempt < max_retries - 1:
                    await asyncio.sleep(retry_delay * (attempt + 1))
                    continue
            logger.error(f"Background Processing Final Error for {user_name}: {e}")
            break

@app.post("/initialize")
async def initialize_user(profile: UserProfile):
    """
    사용자 프로필을 초기 저장합니다.
    """
    await memory.initialize_user(profile.model_dump())
    logger.info(f"User initialized: {profile.name}")
    return {"status": "initialized", "profile": profile}

@app.get("/profile/{user_name}")
async def get_profile(user_name: str):
    profile = await memory.get_user_profile(user_name)
    if not profile:
        raise HTTPException(status_code=404, detail="User not found")
    return profile

@app.get("/context/{user_name}")
async def get_context(user_name: str, summary_limit: int = 5, message_limit: int = 10):
    profile = await memory.get_user_profile(user_name)
    summaries = await memory.get_recent_summaries(user_name, limit=summary_limit)
    messages = await memory.get_recent_messages(user_name, limit=message_limit)
    return {
        "profile": profile,
        "recent_summaries": summaries,
        "recent_messages": messages
    }

@app.post("/summary")
async def save_summary(user_name: str, summary: str, tasks: List[str] = [], session_id: Optional[str] = None):
    await memory.add_chat_record(user_name, "", summary, tasks, {}, session_id)
    return {"status": "success"}

@app.post("/raw_message")
async def save_raw_message(user_name: str, content: str, session_id: Optional[str] = None):
    await memory.add_chat_record(user_name, content, "", [], {}, session_id)
    return {"status": "success"}

@app.post("/chat")
async def chat(request: ChatRequest, background_tasks: BackgroundTasks):
    """
    사용자의 메시지에 맞춰 AI의 답변을 생성합니다.
    """
    user_profile = await memory.get_user_profile(request.user_name)
    if not user_profile:
        raise HTTPException(status_code=400, detail=f"User profile '{request.user_name}' not initialized. Call /initialize first.")
    
    # 세션 ID 결정 (없으면 오늘 날짜 기반 기본값 생성)
    current_session = request.session_id or f"sess_{datetime.now().strftime('%Y%m%d')}"
    
    last_summary = await memory.get_last_summary(request.user_name)
    
    # AI 답변 생성을 위한 프롬프트 구성
    system_instruction = f"""
    당신은 사용자의 AI 반려 로봇입니다. 
    사용자 정보: 이름 {user_profile.get('name')}, 나이 {user_profile.get('age')}, 직업 {user_profile.get('job')}.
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
        background_tasks.add_task(process_chat_history_background, request.user_name, f"User: {request.message}\nAI: {ai_response}", current_session)
        
        return {
            "response": ai_response,
            "persona": user_profile.get('persona'),
            "session_id": current_session
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"LLM Error: {str(e)}")

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.get("/memory")
@app.get("/load")
async def load_memory():
    """
    전체 메모리 데이터를 불러옵니다.
    """
    data = await memory.get_all_data()
    return data

@app.post("/memory")
@app.post("/save")
async def save_memory_data(data: Dict[str, Any]):
    """
    전체 메모리 데이터를 저장(덮어쓰기)합니다.
    """
    await memory.update_all_data(data)
    return {"status": "success", "message": "Memory data updated"}
