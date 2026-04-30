import asyncio
import json
import os
import sys
import requests
from pathlib import Path
from datetime import datetime

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.remote_config import get_remote_url, get_remote_headers, MINDMATE_USER_ID
from app.memory_manager import FileMemoryManager

async def sync_extras():
    if not MINDMATE_USER_ID:
        print("MINDMATE_USER_ID is not set.")
        return

    headers = get_remote_headers()
    
    # 1. Fetch User Name
    profile_url = get_remote_url(f"users/{MINDMATE_USER_ID}")
    profile_response = requests.get(profile_url, headers=headers)
    user_name = MINDMATE_USER_ID
    if profile_response.status_code == 200:
        user_name = profile_response.json().get("user_name", MINDMATE_USER_ID)

    memory = FileMemoryManager(os.getenv("MEMORY_FILE", "data/memory.json"))

    # 2. Sync Diaries
    print(f"Fetching remote diaries for {MINDMATE_USER_ID}...")
    diaries_url = get_remote_url(f"users/{MINDMATE_USER_ID}/diaries")
    response = requests.get(diaries_url, headers=headers)
    if response.status_code == 200:
        diaries = response.json()
        print(f"Found {len(diaries)} remote diaries.")
        for diary in diaries:
            text = diary.get("diary_text", "")
            date = diary.get("diary_date", datetime.now().isoformat())
            # Save as summary record in local memory
            await memory.add_chat_record(
                user_name=user_name,
                raw_text="",
                summary=text,
                tasks=[],
                metadata={"source": "remote_diary_sync", "remote_date": date},
                session_id=f"diary_{date}"
            )
    else:
        print(f"Failed to fetch diaries: {response.status_code}")

    # 3. Sync Tasks
    print(f"Fetching remote tasks for {MINDMATE_USER_ID}...")
    tasks_url = get_remote_url(f"users/{MINDMATE_USER_ID}/tasks")
    response = requests.get(tasks_url, headers=headers)
    if response.status_code == 200:
        tasks_list = response.json()
        print(f"Found {len(tasks_list)} remote tasks.")
        all_tasks = [t.get("task_text", "") for t in tasks_list]
        if all_tasks:
            # Add a single record with all tasks or multiple? 
            # Local memory typically stores tasks per interaction/summary.
            # We'll store them in a special sync record.
            await memory.add_chat_record(
                user_name=user_name,
                raw_text="[Remote Task Sync]",
                summary="Synchronized tasks from remote server.",
                tasks=all_tasks,
                metadata={"source": "remote_task_sync"},
                session_id="task_sync_initial"
            )
    else:
        print(f"Failed to fetch tasks: {response.status_code}")

    print("Extras synchronization complete.")

if __name__ == "__main__":
    asyncio.run(sync_extras())
