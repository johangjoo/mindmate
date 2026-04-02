import json
import os
import asyncio
from datetime import datetime
from typing import Dict, List, Optional, Any
from abc import ABC, abstractmethod

# Motor (Async MongoDB)
try:
    from motor.motor_asyncio import AsyncIOMotorClient
    MOTOR_AVAILABLE = True
except ImportError:
    MOTOR_AVAILABLE = False

class BaseMemoryManager(ABC):
    @abstractmethod
    async def initialize_user(self, profile: Dict[str, Any]):
        pass

    @abstractmethod
    async def get_user_profile(self, user_name: str) -> Optional[Dict[str, Any]]:
        pass

    @abstractmethod
    async def get_last_summary(self, user_name: str) -> str:
        pass

    @abstractmethod
    async def get_recent_summaries(self, user_name: str, limit: int = 5) -> List[Dict[str, Any]]:
        pass

    @abstractmethod
    async def get_recent_messages(self, user_name: str, limit: int = 10) -> List[Dict[str, Any]]:
        pass

    @abstractmethod
    async def add_chat_record(self, user_name: str, raw_text: str, summary: str, tasks: List[str], metadata: Optional[Dict[str, Any]] = None, session_id: Optional[str] = None):
        pass

class FileMemoryManager(BaseMemoryManager):
    def __init__(self, file_path: str = "data/memory.json"):
        self.file_path = file_path
        self._ensure_file_exists()

    def _ensure_file_exists(self):
        if not os.path.exists(self.file_path):
            # Ensure directory exists
            os.makedirs(os.path.dirname(self.file_path), exist_ok=True)
            with open(self.file_path, 'w', encoding='utf-8') as f:
                json.dump({"users": {}}, f, indent=4, ensure_ascii=False)

    def _load(self) -> Dict[str, Any]:
        try:
            with open(self.file_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except:
            return {"users": {}}

    def _save(self, data: Dict[str, Any]):
        with open(self.file_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4, ensure_ascii=False)

    async def initialize_user(self, profile: Dict[str, Any]):
        user_name = profile.get("name")
        data = self._load()
        if user_name not in data["users"]:
            data["users"][user_name] = {
                "user_profile": profile,
                "core_index": [],
                "data_store": {"tasks": {}, "summaries": {}, "raw_texts": {}, "metadata": {}}
            }
        else:
            data["users"][user_name]["user_profile"].update(profile)
        self._save(data)

    async def get_user_profile(self, user_name: str) -> Optional[Dict[str, Any]]:
        data = self._load()
        user_data = data.get("users", {}).get(user_name)
        return user_data.get("user_profile") if user_data else None

    async def get_last_summary(self, user_name: str) -> str:
        summaries = await self.get_recent_summaries(user_name, limit=1)
        return summaries[0].get("summary", "") if summaries else ""

    async def get_recent_summaries(self, user_name: str, limit: int = 5) -> List[Dict[str, Any]]:
        data = self._load()
        user_data = data.get("users", {}).get(user_name)
        if not user_data: return []
        
        results = []
        indices = user_data.get("core_index", [])[-limit:]
        for idx in reversed(indices):
            ref = idx["summary_ref"]
            results.append({
                "summary": user_data["data_store"]["summaries"].get(ref, ""),
                "tasks": user_data["data_store"]["tasks"].get(ref, []),
                "timestamp": idx["date"]
            })
        return results

    async def get_recent_messages(self, user_name: str, limit: int = 10) -> List[Dict[str, Any]]:
        data = self._load()
        user_data = data.get("users", {}).get(user_name)
        if not user_data: return []
        
        results = []
        indices = user_data.get("core_index", [])[-limit:]
        for idx in reversed(indices):
            ref = idx["raw_ref"]
            results.append({
                "content": user_data["data_store"]["raw_texts"].get(ref, ""),
                "timestamp": idx["date"]
            })
        return results

    async def add_chat_record(self, user_name: str, raw_text: str, summary: str, tasks: List[str], metadata: Optional[Dict[str, Any]] = None, session_id: Optional[str] = None):
        data = self._load()
        if user_name not in data["users"]: 
            await self.initialize_user({"name": user_name})
            data = self._load()
        
        user_data = data["users"][user_name]
        record_id = str(len(user_data["core_index"]) + 1)
        
        user_data["data_store"]["raw_texts"][record_id] = raw_text
        user_data["data_store"]["summaries"][record_id] = summary
        user_data["data_store"]["tasks"][record_id] = tasks
        user_data["data_store"]["metadata"][record_id] = metadata or {}
        
        user_data["core_index"].append({
            "id": record_id, "date": datetime.now().isoformat(), "session_id": session_id,
            "task_ref": record_id, "summary_ref": record_id, "raw_ref": record_id, "metadata_ref": record_id
        })
        self._save(data)

class MongoMemoryManager(BaseMemoryManager):
    def __init__(self, mongodb_uri: str, db_name: str = "mindmate"):
        if not MOTOR_AVAILABLE:
            raise ImportError("motor package is required for MongoMemoryManager")
        self.client = AsyncIOMotorClient(mongodb_uri)
        self.db = self.client[db_name]
        self.users = self.db["users"]
        self.records = self.db["records"]

    async def initialize_user(self, profile: Dict[str, Any]):
        user_name = profile.get("name")
        await self.users.update_one(
            {"name": user_name},
            {"$set": {"profile": profile, "updated_at": datetime.now()}},
            upsert=True
        )

    async def get_user_profile(self, user_name: str) -> Optional[Dict[str, Any]]:
        user = await self.users.find_one({"name": user_name})
        return user.get("profile") if user else None

    async def get_last_summary(self, user_name: str) -> str:
        last_record = await self.records.find_one(
            {"user_name": user_name},
            sort=[("timestamp", -1)]
        )
        return last_record.get("summary", "") if last_record else ""

    async def get_recent_summaries(self, user_name: str, limit: int = 5) -> List[Dict[str, Any]]:
        cursor = self.records.find({"user_name": user_name}).sort("timestamp", -1).limit(limit)
        return [{"summary": r["summary"], "tasks": r["tasks"], "timestamp": r["timestamp"].isoformat()} async for r in cursor]

    async def get_recent_messages(self, user_name: str, limit: int = 10) -> List[Dict[str, Any]]:
        cursor = self.records.find({"user_name": user_name}).sort("timestamp", -1).limit(limit)
        return [{"content": r["raw_text"], "timestamp": r["timestamp"].isoformat()} async for r in cursor]

    async def add_chat_record(self, user_name: str, raw_text: str, summary: str, tasks: List[str], metadata: Optional[Dict[str, Any]] = None, session_id: Optional[str] = None):
        await self.records.insert_one({
            "user_name": user_name,
            "session_id": session_id,
            "raw_text": raw_text,
            "summary": summary,
            "tasks": tasks,
            "metadata": metadata or {},
            "timestamp": datetime.now()
        })

def get_memory_manager() -> BaseMemoryManager:
    mongo_uri = os.getenv("MONGODB_URI")
    if mongo_uri:
        return MongoMemoryManager(mongo_uri)
    return FileMemoryManager(os.getenv("MEMORY_FILE", "data/memory.json"))

# Alias for backward compatibility
MemoryManager = FileMemoryManager
