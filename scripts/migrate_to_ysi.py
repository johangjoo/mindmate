import json
import sqlite3
import os
from pathlib import Path
from datetime import datetime

# Import YSI DB helper
import sys
sys.path.append(str(Path(__file__).resolve().parent.parent))
from realtime_app.db import db_helper

def migrate():
    memory_json_path = "data/memory.json"
    if not os.path.exists(memory_json_path):
        print(f"Error: {memory_json_path} not found.")
        return

    print(f"Reading {memory_json_path}...")
    with open(memory_json_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    users = data.get("users", {})
    print(f"Found {len(users)} users. Starting migration...")

    for user_name, user_data in users.items():
        profile = user_data.get("user_profile", {})
        user_id = profile.get("name", user_name)
        
        print(f"Migrating user: {user_id}")
        db_helper.upsert_user_profile(
            user_id=user_id,
            name=profile.get("name"),
            age=profile.get("age"),
            job=profile.get("job"),
            persona=profile.get("persona"),
            profile=profile
        )

        data_store = user_data.get("data_store", {})
        raw_texts = data_store.get("raw_texts", {})
        summaries = data_store.get("summaries", {})
        tasks = data_store.get("tasks", {})
        metadata = data_store.get("metadata", {})

        # Migrate raw messages and summaries
        # In memory.json, they are linked by ID in core_index
        for idx_entry in user_data.get("core_index", []):
            rid = idx_entry.get("id")
            raw_ref = idx_entry.get("raw_ref")
            sum_ref = idx_entry.get("summary_ref")
            timestamp = idx_entry.get("date")
            session_id = idx_entry.get("session_id")

            interaction_id = session_id or f"migrated_{rid}"
            
            # Save raw message
            raw_content = raw_texts.get(raw_ref, "")
            if raw_content:
                # Basic split if it contains "User:" and "AI:"
                if "User:" in raw_content and "AI:" in raw_content:
                    parts = raw_content.split("AI:")
                    user_part = parts[0].replace("User:", "").strip()
                    ai_part = parts[1].strip()
                    
                    db_helper.save_raw_message(user_id, "user", user_part, interaction_id=interaction_id)
                    db_helper.save_raw_message(user_id, "assistant", ai_part, interaction_id=interaction_id)
                else:
                    db_helper.save_raw_message(user_id, "user", raw_content, interaction_id=interaction_id)

            # Save summary
            summary_text = summaries.get(sum_ref, "")
            if summary_text:
                db_helper.save_conversation_summary(
                    user_id=user_id,
                    summary_text=summary_text,
                    interaction_id=interaction_id,
                    tasks=tasks.get(sum_ref, []),
                    metadata=metadata.get(rid, {})
                )

    print("Migration completed successfully!")

if __name__ == "__main__":
    migrate()
