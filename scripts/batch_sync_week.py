import asyncio
import os
import json
import requests
from scripts.openai_task_organizer import analyze_with_openai, save_diaries, save_tasks, get_context

# Configuration
SERVER_URL = "https://mindmate.brewertranslator.cloud"
USER_ID = "johangjoo"
API_KEY = "mk_a5af41a863e38ef3eaa5d010ed7d3a383edc8a0f195d116313f88b6c6068eede"

def get_headers():
    return {
        "X-API-Key": API_KEY,
        "Content-Type": "application/json"
    }

def process_batch():
    dates = [
        '2026-03-15', '2026-03-16', '2026-03-17', '2026-03-18', 
        '2026-03-19', '2026-03-20', '2026-03-21', '2026-03-22'
    ]
    
    for date in dates:
        print(f"\n--- Processing Date: {date} ---")
        url = f"{SERVER_URL}/users/{USER_ID}/interactions"
        try:
            response = requests.get(url, headers=get_headers(), params={"interaction_date": date})
            if response.status_code == 200:
                data = response.json()
                if data:
                    text = data[0].get('conversation_text', '')
                    print(f"Found interaction for {date}. Analyzing...")
                    analysis = analyze_with_openai(text)
                    
                    save_diaries(USER_ID, analysis.get('diaries', []), date=date)
                    save_tasks(USER_ID, analysis.get('tasks', []), date=date)
                else:
                    print(f"No interaction data found for {date}.")
            else:
                print(f"Error fetching data for {date}: {response.status_code}")
        except Exception as e:
            print(f"Failed to process {date}: {e}")

    print("\n--- Batch Processing Complete ---")
    get_context(USER_ID)

if __name__ == "__main__":
    process_batch()
