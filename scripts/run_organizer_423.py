import os
import json
import requests
import sys

# Ensure we can import from the current directory
sys.path.append(os.getcwd())

from openai_task_organizer import analyze_with_openai, save_diaries, save_tasks, get_context

# Configuration
SERVER_URL = "https://mindmate.brewertranslator.cloud"
USER_ID = "johangjoo"
API_KEY = "mk_a5af41a863e38ef3eaa5d010ed7d3a383edc8a0f195d116313f88b6c6068eede"

def get_headers():
    return {
        "X-API-Key": API_KEY,
        "Content-Type": "application/json"
    }

def process_date(date: str):
    print(f"\n--- Processing Date: {date} ---")
    url = f"{SERVER_URL}/users/{USER_ID}/interactions"
    try:
        response = requests.get(url, headers=get_headers(), params={"interaction_date": date})
        if response.status_code == 200:
            data = response.json()
            if data:
                full_text = "\n".join([item.get('conversation_text', '') for item in data])
                print(f"Found {len(data)} interaction(s) for {date}. Analyzing with GPT-5.5 Persona...")
                analysis = analyze_with_openai(full_text, base_date=date)
                
                save_diaries(USER_ID, analysis.get('diaries', []), date=date)
                save_tasks(USER_ID, analysis.get('tasks', []), date=date)
                
                get_context(USER_ID)
            else:
                print(f"No interaction data found for {date}.")
        else:
            print(f"Error fetching data for {date}: {response.status_code}")
    except Exception as e:
        print(f"Failed to process {date}: {e}")

if __name__ == "__main__":
    process_date("2026-04-23")
