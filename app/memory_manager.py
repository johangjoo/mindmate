import json
import os
import threading
from datetime import datetime
from typing import Dict, List, Optional, Any

class MemoryManager:
    def __init__(self, file_path: str = "memory.json"):
        self.file_path = file_path
        self.lock = threading.Lock()
        self._ensure_file_exists()

    def _ensure_file_exists(self):
        if not os.path.exists(self.file_path):
            initial_data = {
                "user_profile": {},
                "core_index": [],
                "data_store": {
                    "tasks": {},
                    "summaries": {},
                    "raw_texts": {}
                }
            }
            self._save(initial_data)

    def _load(self) -> Dict[str, Any]:
        with self.lock:
            try:
                if not os.path.exists(self.file_path):
                    return self._create_initial_data()
                with open(self.file_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError) as e:
                # 파일이 깨졌거나 읽을 수 없는 경우 초기 데이터 반환
                print(f"Error loading memory file: {e}. Returning initial data.")
                return self._create_initial_data()

    def _save(self, data: Dict[str, Any]):
        with self.lock:
            try:
                with open(self.file_path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, indent=4, ensure_ascii=False)
            except IOError as e:
                print(f"Error saving memory file: {e}")

    def _create_initial_data(self) -> Dict[str, Any]:
        return {
            "user_profile": {},
            "core_index": [],
            "data_store": {
                "tasks": {},
                "summaries": {},
                "raw_texts": {}
            }
        }

    def initialize_user(self, profile: Dict[str, Any]):
        data = self._load()
        data["user_profile"] = profile
        data["core_index"] = []
        data["data_store"] = {
            "tasks": {},
            "summaries": {},
            "raw_texts": {}
        }
        self._save(data)

    def get_user_profile(self) -> Dict[str, Any]:
        data = self._load()
        return data.get("user_profile", {})

    def get_last_summary(self) -> str:
        data = self._load()
        core_index = data.get("core_index", [])
        if not core_index:
            return ""
        
        last_entry = core_index[-1]
        summary_id = last_entry.get("summary_ref")
        return data["data_store"]["summaries"].get(summary_id, "")

    def add_chat_record(self, raw_text: str, summary: str, tasks: List[str]):
        data = self._load()
        
        record_id = str(len(data["core_index"]) + 1)
        timestamp = datetime.now().isoformat()
        
        # Update data_store
        data["data_store"]["raw_texts"][record_id] = raw_text
        data["data_store"]["summaries"][record_id] = summary
        data["data_store"]["tasks"][record_id] = tasks
        
        # Update core_index
        index_entry = {
            "id": record_id,
            "date": timestamp,
            "task_ref": record_id,
            "summary_ref": record_id,
            "raw_ref": record_id
        }
        data["core_index"].append(index_entry)
        
        self._save(data)
