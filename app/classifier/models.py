from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime

class Interaction(BaseModel):
    id: Optional[str] = None
    user_name: str
    content: str
    timestamp: datetime
    metadata: Optional[dict] = {}

class Diary(BaseModel):
    user_name: str
    original_text: str
    summary: str
    timestamp: datetime
    mood: Optional[str] = None

class Task(BaseModel):
    user_name: str
    description: str
    due_date: Optional[str] = None
    status: str = "pending"
    timestamp: datetime

class ClassificationResponse(BaseModel):
    diaries: List[Diary]
    tasks: List[Task]
