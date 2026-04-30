import asyncio
import json
import os
import sys
import requests
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.remote_config import get_remote_url, get_remote_headers, MINDMATE_USER_ID
from app.memory_manager import get_memory_manager

async def sync_profile():
    if not MINDMATE_USER_ID:
        print("MINDMATE_USER_ID is not set.")
        return

    print(f"Fetching remote profile for {MINDMATE_USER_ID}...")
    profile_url = get_remote_url(f"users/{MINDMATE_USER_ID}")
    headers = get_remote_headers()
    
    response = requests.get(profile_url, headers=headers)
    if response.status_code != 200:
        print(f"Failed to fetch profile: {response.status_code} - {response.text}")
        return

    remote_profile = response.json()
    print(f"Remote Profile: {remote_profile}")

    # Local initialization
    from app.memory_manager import FileMemoryManager
    memory = FileMemoryManager(os.getenv("MEMORY_FILE", "data/memory.json"))
    
    # Map remote fields to local UserProfile schema if needed
    # Local schema: name, age, job, persona
    local_profile = {
        "name": remote_profile.get("user_id"), # Using user_id as name key in local memory
        "age": remote_profile.get("age", 0),
        "job": remote_profile.get("job", "unknown"),
        "persona": remote_profile.get("persona", "default")
    }
    
    # Actually remote_profile has 'user_name' which might be better
    local_profile["name"] = remote_profile.get("user_name", remote_profile.get("user_id"))

    print(f"Initializing local memory with profile: {local_profile}")
    await memory.initialize_user(local_profile)
    print("Local memory updated.")

if __name__ == "__main__":
    asyncio.run(sync_profile())
