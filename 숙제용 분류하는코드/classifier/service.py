import os
import json
import logging
from typing import List, Dict, Any
from datetime import datetime
from motor.motor_asyncio import AsyncIOMotorClient
from google import genai
from .models import Interaction, Diary, Task, ClassificationResponse
from dotenv import load_dotenv

load_dotenv()

# 로깅 설정
logger = logging.getLogger(__name__)

class ClassifierService:
    def __init__(self):
        self.mongo_uri = os.getenv("MONGO_URI", "mongodb://localhost:27017")
        self.db_name = os.getenv("MONGO_DB_NAME", "mindmate")
        self.client = AsyncIOMotorClient(self.mongo_uri)
        self.db = self.client[self.db_name]
        self.interactions_collection = self.db["interactions"]
        
        self.api_key = os.getenv("GOOGLE_API_KEY")
        self.genai_client = genai.Client(api_key=self.api_key)
        self.model_id = "gemini-1.5-flash" 

    async def fetch_interactions(self, user_name: str = None, limit: int = 50) -> List[Interaction]:
        query = {}
        if user_name:
            query["user_name"] = user_name
            
        cursor = self.interactions_collection.find(query).sort("timestamp", -1).limit(limit)
        interactions = []
        async for doc in cursor:
            # MongoDB _id 처리
            doc["id"] = str(doc.pop("_id"))
            # Pydantic 모델 변환
            # timestamp가 문자열인 경우 변환 시도
            if isinstance(doc.get("timestamp"), str):
                try:
                    doc["timestamp"] = datetime.fromisoformat(doc["timestamp"])
                except:
                    doc["timestamp"] = datetime.now()
            elif not doc.get("timestamp"):
                doc["timestamp"] = datetime.now()
                
            interactions.append(Interaction(**doc))
        return interactions

    async def classify_interactions(self, interactions: List[Interaction]) -> ClassificationResponse:
        if not interactions:
            return ClassificationResponse(diaries=[], tasks=[])

        # LLM 프롬프트 작성
        interactions_text = ""
        for i, inter in enumerate(interactions):
            interactions_text += f"[{i}] {inter.user_name}: {inter.content} (Time: {inter.timestamp})\n"

        prompt = f"""
        아래의 대화 내용(interactions)을 분석해서 'Diary'와 'Task'로 분류해줘.
        
        [분류 기준]
        1. Diary (일기/기억): 사용자의 감정, 생각, 일상적인 경험, 중요한 사실, 대화의 핵심 요약. 
           - 'original_text': 대화 원문
           - 'summary': 핵심 요약 및 감정 분석 포함
           - 'mood': 감정 상태 (기쁨, 슬픔, 평온, 불안 등)
        2. Task (할 일/일정): 구체적인 약속, 수행해야 할 일, 마감 기한이 있는 항목. 
           - 'description': 구체적인 수행 내용
           - 'due_date': 날짜나 시간 정보가 있다면 ISO 형식이나 텍스트로 추출
        
        [주의사항]
        - 한 대화 내용이 일기와 할 일 둘 다 해당될 수 있어.
        - 정보가 없는 경우 빈 리스트를 반환해.
        - 반드시 아래 JSON 형식을 지켜줘.

        JSON 형식 예시:
        {{
            "diaries": [
                {{"index": 0, "summary": "어제 잠을 잘 못 잤다고 함. 피곤해 보임.", "mood": "피곤함"}}
            ],
            "tasks": [
                {{"index": 0, "description": "비타민 챙겨 먹기", "due_date": "매일"}}
            ]
        }}

        대화 목록:
        {interactions_text}
        """

        try:
            response = self.genai_client.models.generate_content(
                model=self.model_id, 
                contents=prompt
            )
            response_text = response.text.strip()
            
            # Markdown 코드 블록 제거
            if "```json" in response_text:
                response_text = response_text.split("```json")[1].split("```")[0].strip()
            elif "```" in response_text:
                response_text = response_text.split("```")[1].split("```")[0].strip()
            
            analysis = json.loads(response_text)
            
            diaries = []
            for d in analysis.get("diaries", []):
                idx = d.get("index")
                if idx is not None and 0 <= idx < len(interactions):
                    inter = interactions[idx]
                    diaries.append(Diary(
                        user_name=inter.user_name,
                        original_text=inter.content,
                        summary=d.get("summary", ""),
                        timestamp=inter.timestamp,
                        mood=d.get("mood")
                    ))
            
            tasks = []
            for t in analysis.get("tasks", []):
                idx = t.get("index")
                if idx is not None and 0 <= idx < len(interactions):
                    inter = interactions[idx]
                    tasks.append(Task(
                        user_name=inter.user_name,
                        description=t.get("description", ""),
                        due_date=t.get("due_date"),
                        timestamp=inter.timestamp
                    ))
                    
            return ClassificationResponse(diaries=diaries, tasks=tasks)
            
        except Exception as e:
            logger.error(f"Classification Error: {e}")
            return ClassificationResponse(diaries=[], tasks=[])

    async def save_results(self, response: ClassificationResponse):
        """
        필요 시 결과를 다른 컬렉션(diaries, tasks)에 저장하는 로직을 추가할 수 있습니다.
        현재는 단순히 분류 결과를 반환하는 기능에 집중합니다.
        """
        if response.diaries:
            diaries_dicts = [d.model_dump() for d in response.diaries]
            # timestamp가 datetime 객체이므로 MongoDB에 직접 저장 가능
            await self.db["diaries"].insert_many(diaries_dicts)
            
        if response.tasks:
            tasks_dicts = [t.model_dump() for t in response.tasks]
            await self.db["tasks"].insert_many(tasks_dicts)
