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

async def sync_interactions():
    if not MINDMATE_USER_ID:
        print("MINDMATE_USER_ID is not set.")
        return

    print(f"Fetching remote interactions for {MINDMATE_USER_ID}...")
    interactions_url = get_remote_url(f"users/{MINDMATE_USER_ID}/interactions")
    headers = get_remote_headers()
    params = {"limit": 50}
    
    response = requests.get(interactions_url, headers=headers, params=params)
    if response.status_code != 200:
        print(f"Failed to fetch interactions: {response.status_code} - {response.text}")
        return

    interactions = response.json()
    print(f"Found {len(interactions)} remote interactions.")

    # Local initialization
    memory = FileMemoryManager(os.getenv("MEMORY_FILE", "data/memory.json"))
    
    # Get local user profile to confirm name mapping
    profile_url = get_remote_url(f"users/{MINDMATE_USER_ID}")
    profile_response = requests.get(profile_url, headers=headers)
    user_name = MINDMATE_USER_ID
    if profile_response.status_code == 200:
        user_name = profile_response.json().get("user_name", MINDMATE_USER_ID)

    # Add records to local memory
    # FileMemoryManager.add_chat_record(user_name, raw_text, summary, tasks, metadata, session_id)
    for interaction in interactions:
        raw_text = interaction.get("conversation_text", "")
        # The remote interaction schema doesn't seem to separate summary/tasks in the list response
        # It's mostly raw_text. We'll store it as raw_text for now.
        # We can try to extract session_id or timestamp
        timestamp = interaction.get("interaction_date", datetime.now().isoformat())
        
        print(f"Syncing interaction from {timestamp}...")
        # Since we don't have a direct 'add raw message' in the base add_chat_record without summary,
        # we'll use the existing method which takes both.
        await memory.add_chat_record(
            user_name=user_name,
            raw_text=raw_text,
            summary="", # No summary provided in basic interaction list
            tasks=[],
            metadata={"source": "remote_sync", "remote_date": timestamp},
            session_id=f"remote_{timestamp}"
        )

    print("Interactions synchronization complete.")

if __name__ == "__main__":
    asyncio.run(sync_interactions())
