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
    
    # YSI 호환을 위한 추가 메서드들
    @abstractmethod
    async def save_raw_message(self, user_name: str, role: str, content: str, interaction_id: Optional[str] = None, metadata: Optional[Dict[str, Any]] = None):
        pass

    @abstractmethod
    async def save_conversation_summary(self, user_name: str, summary_text: str, interaction_id: Optional[str] = None, tasks: List[str] = None, keywords: List[str] = None, metadata: Optional[Dict[str, Any]] = None):
        pass

    @abstractmethod
    async def search_summaries(self, user_name: str, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        pass

    @abstractmethod
    async def get_all_data(self) -> Dict[str, Any]:
        pass

    @abstractmethod
    async def update_all_data(self, data: Dict[str, Any]):
        pass

class FileMemoryManager(BaseMemoryManager):
    def __init__(self, file_path: str = "data/memory.json"):
        self.file_path = file_path
        self._ensure_file_exists()

    def _ensure_file_exists(self):
        if not os.path.exists(self.file_path):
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
        indices = user_data.get("core_index", [])
        # summary_ref가 있는 항목들만 필터링
        summary_indices = [idx for idx in indices if "summary_ref" in idx and idx["summary_ref"] in user_data["data_store"]["summaries"]]
        
        for idx in reversed(summary_indices[-limit:]):
            ref = idx["summary_ref"]
            results.append({
                "summary": user_data["data_store"]["summaries"].get(ref, ""),
                "tasks": user_data["data_store"]["tasks"].get(ref, []),
                "timestamp": idx["date"],
                "interaction_id": idx.get("session_id")
            })
        return results

    async def get_recent_messages(self, user_name: str, limit: int = 10) -> List[Dict[str, Any]]:
        data = self._load()
        user_data = data.get("users", {}).get(user_name)
        if not user_data: return []
        
        results = []
        indices = user_data.get("core_index", [])
        raw_indices = [idx for idx in indices if "raw_ref" in idx and idx["raw_ref"] in user_data["data_store"]["raw_texts"]]
        
        for idx in reversed(raw_indices[-limit:]):
            ref = idx["raw_ref"]
            results.append({
                "content": user_data["data_store"]["raw_texts"].get(ref, ""),
                "timestamp": idx["date"],
                "interaction_id": idx.get("session_id")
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
        if "metadata" not in user_data["data_store"]: user_data["data_store"]["metadata"] = {}
        user_data["data_store"]["metadata"][record_id] = metadata or {}
        
        user_data["core_index"].append({
            "id": record_id, "date": datetime.now().isoformat(), "session_id": session_id,
            "task_ref": record_id, "summary_ref": record_id, "raw_ref": record_id, "metadata_ref": record_id
        })
        self._save(data)

    async def save_raw_message(self, user_name: str, role: str, content: str, interaction_id: Optional[str] = None, metadata: Optional[Dict[str, Any]] = None):
        data = self._load()
        if user_name not in data["users"]: await self.initialize_user({"name": user_name}); data = self._load()
        
        user_data = data["users"][user_name]
        record_id = f"raw_{len(user_data['core_index']) + 1}"
        
        formatted_content = f"{role.title()}: {content}"
        user_data["data_store"]["raw_texts"][record_id] = formatted_content
        
        user_data["core_index"].append({
            "id": record_id, "date": datetime.now().isoformat(), "session_id": interaction_id,
            "raw_ref": record_id
        })
        self._save(data)

    async def save_conversation_summary(self, user_name: str, summary_text: str, interaction_id: Optional[str] = None, tasks: List[str] = None, keywords: List[str] = None, metadata: Optional[Dict[str, Any]] = None):
        data = self._load()
        if user_name not in data["users"]: await self.initialize_user({"name": user_name}); data = self._load()
        
        user_data = data["users"][user_name]
        record_id = f"sum_{len(user_data['core_index']) + 1}"
        
        user_data["data_store"]["summaries"][record_id] = summary_text
        user_data["data_store"]["tasks"][record_id] = tasks or []
        if "metadata" not in user_data["data_store"]: user_data["data_store"]["metadata"] = {}
        user_data["data_store"]["metadata"][record_id] = {**(metadata or {}), "keywords": keywords or []}
        
        user_data["core_index"].append({
            "id": record_id, "date": datetime.now().isoformat(), "session_id": interaction_id,
            "summary_ref": record_id, "task_ref": record_id
        })
        self._save(data)

    async def search_summaries(self, user_name: str, query: str, limit: int = 5) -> List[Dict[str, Any]]:
        data = self._load()
        user_data = data.get("users", {}).get(user_name)
        if not user_data: return []
        
        results = []
        summaries = user_data["data_store"]["summaries"]
        for ref, text in summaries.items():
            if query.lower() in text.lower():
                results.append({"summary": text, "ref": ref})
                if len(results) >= limit: break
        return results

    async def get_all_data(self) -> Dict[str, Any]:
        return self._load()

    async def update_all_data(self, data: Dict[str, Any]):
        self._save(data)

class MongoMemoryManager(BaseMemoryManager):
    def __init__(self, mongodb_uri: str, db_name: str = "mindmate"):
        if not MOTOR_AVAILABLE: raise ImportError("motor required")
        self.client = AsyncIOMotorClient(mongodb_uri); self.db = self.client[db_name]
        self.users = self.db["users"]; self.records = self.db["records"]

    async def initialize_user(self, profile: Dict[str, Any]):
        await self.users.update_one({"name": profile["name"]}, {"$set": {"profile": profile, "updated_at": datetime.now()}}, upsert=True)

    async def get_user_profile(self, user_name: str) -> Optional[Dict[str, Any]]:
        user = await self.users.find_one({"name": user_name})
        return user.get("profile") if user else None

    async def get_last_summary(self, user_name: str) -> str:
        r = await self.records.find_one({"user_name": user_name}, sort=[("timestamp", -1)])
        return r.get("summary", "") if r else ""

    async def get_recent_summaries(self, user_name: str, limit: int = 5) -> List[Dict[str, Any]]:
        c = self.records.find({"user_name": user_name}).sort("timestamp", -1).limit(limit)
        return [{"summary": r["summary"], "tasks": r["tasks"], "timestamp": r.get("timestamp", "").isoformat() if hasattr(r.get("timestamp"), "isoformat") else str(r.get("timestamp"))} async for r in c]

    async def get_recent_messages(self, user_name: str, limit: int = 10) -> List[Dict[str, Any]]:
        c = self.records.find({"user_name": user_name}).sort("timestamp", -1).limit(limit)
        return [{"content": r["raw_text"], "timestamp": str(r.get("timestamp"))} async for r in c]

    async def add_chat_record(self, user_name: str, raw_text: str, summary: str, tasks: List[str], metadata: Optional[Dict[str, Any]] = None, session_id: Optional[str] = None):
        await self.records.insert_one({"user_name": user_name, "session_id": session_id, "raw_text": raw_text, "summary": summary, "tasks": tasks, "metadata": metadata or {}, "timestamp": datetime.now()})

    async def save_raw_message(self, user_name, role, content, interaction_id=None, metadata=None):
        await self.add_chat_record(user_name, f"{role}: {content}", "", [], metadata, interaction_id)

    async def save_conversation_summary(self, user_name, summary_text, interaction_id=None, tasks=None, keywords=None, metadata=None):
        await self.add_chat_record(user_name, "", summary_text, tasks or [], {**(metadata or {}), "keywords": keywords}, interaction_id)

    async def search_summaries(self, user_name, query, limit=5):
        c = self.records.find({"user_name": user_name, "summary": {"$regex": query, "$options": "i"}}).limit(limit)
        return [{"summary": r["summary"]} async for r in c]

    async def get_all_data(self) -> Dict[str, Any]:
        users = await self.users.find().to_list(length=1000)
        records = await self.records.find().to_list(length=1000)
        return {"users": users, "records": records}

    async def update_all_data(self, data: Dict[str, Any]):
        # Mongo의 경우 전체 업데이트는 복잡할 수 있으나, 일단 구현
        if "users" in data:
            for user in data["users"]:
                await self.users.update_one({"name": user["name"]}, {"$set": user}, upsert=True)
        if "records" in data:
            for record in data["records"]:
                await self.records.update_one({"_id": record["_id"]}, {"$set": record}, upsert=True)

def get_memory_manager() -> BaseMemoryManager:
    mongo_uri = os.getenv("MONGODB_URI")
    if mongo_uri: return MongoMemoryManager(mongo_uri)
    return FileMemoryManager(os.getenv("MEMORY_FILE", "data/memory.json"))

MemoryManager = FileMemoryManager
