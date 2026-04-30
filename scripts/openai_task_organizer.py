import os
import json
import requests
from openai import OpenAI
from dotenv import load_dotenv
from typing import List, Dict, Any

# Load environment variables
load_dotenv()

# Remote Server Configuration (using provided details or env)
SERVER_URL = os.getenv("MINDMATE_SERVER_URL", "https://mindmate.brewertranslator.cloud/").rstrip("/")
USER_ID = os.getenv("MINDMATE_USER_ID", "johangjoo")
CURRENT_API_KEY = os.getenv("MINDMATE_API_KEY", "mk_a5af41a863e38ef3eaa5d010ed7d3a383edc8a0f195d116313f88b6c6068eede")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")

# Initialize OpenAI Client
client = OpenAI(api_key=OPENAI_API_KEY)

def get_headers():
    return {
        "X-API-Key": CURRENT_API_KEY,
        "Content-Type": "application/json"
    }

def initialize_user(name: str, age: int, job: str, persona: str):
    """1. POST /users로 사용자 프로필 생성"""
    global CURRENT_API_KEY
    url = f"{SERVER_URL}/users"
    payload = {
        "user_name": name,
        "age": age,
        "job": job,
        "persona": persona
    }
    print(f"[1] Initializing user: {name}...")
    response = requests.post(url, json=payload, headers=get_headers())
    if response.status_code == 200:
        data = response.json()
        new_user_id = data.get('user_id')
        new_api_key = data.get('api_key')
        print(f"    Success: User ID is {new_user_id}")
        if new_api_key:
            print("    New API Key received and updated for this session.")
            CURRENT_API_KEY = new_api_key
        return new_user_id
    else:
        print(f"    Error: {response.status_code} - {response.text}")
        return None

def ingest_raw_text(user_id: str, text: str):
    """2. POST /users/{user_id}/ingest-text로 사용자 발화 원문 저장"""
    url = f"{SERVER_URL}/users/{user_id}/ingest-text"
    payload = {
        "raw_text": text
    }
    print(f"[2] Ingesting raw text for {user_id}...")
    response = requests.post(url, json=payload, headers=get_headers())
    if response.status_code == 200:
        print("    Success: Raw text stored.")
        return True
    else:
        print(f"    Error: {response.status_code} - {response.text}")
        return False

def analyze_with_openai(text: str) -> Dict[str, List[str]]:
    """OpenAI를 사용하여 텍스트를 Diary와 Task로 분류 (높은 압축률 적용)"""
    print("[3] Analyzing text with OpenAI (High Compression Mode)...")
    prompt = f"""
    아래 대화 내용을 분석해서 1) 핵심만 압축한 일기(Diary)와 2) 할 일(Task) 리스트를 추출해줘.
    
    [지침 - Diary]
    - 원문을 그대로 나열하지 말고, 전체적인 맥락과 감정의 핵심을 '매우 짧고 간결하게' 요약해.
    - 한 문장당 10~20자 내외로 압축률을 높여서 추상화해.
    - 예: "친구와 햄버거를 먹어서 즐거웠다" -> "친구와 식사하며 느낀 소소한 행복"
    
    [지침 - Task]
    - 사용자가 해야 할 일, 약속, 목표를 명확하게 추출해.
    
    [출력 형식]
    - 반드시 JSON 형식으로 응답해줘.
    {{
        "diaries": ["압축 요약1", "압축 요약2"],
        "tasks": ["할일1", "할일2"]
    }}
    
    대화 내용:
    {text}
    """
    
    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"}
        )
        result = json.loads(response.choices[0].message.content)
        print(f"    Found {len(result.get('diaries', []))} diaries and {len(result.get('tasks', []))} tasks.")
        return result
    except Exception as e:
        print(f"    OpenAI Error: {e}")
        return {"diaries": [], "tasks": []}

def save_diaries(user_id: str, diaries: List[str], date: str = None):
    """3. POST /users/{user_id}/diaries로 일기 저장"""
    url = f"{SERVER_URL}/users/{user_id}/diaries"
    for text in diaries:
        payload = {"diary_text": text}
        if date:
            payload["diary_date"] = date
        print(f"    Saving diary ({date or 'today'}): {text[:30]}...")
        requests.post(url, json=payload, headers=get_headers())

def save_tasks(user_id: str, tasks: List[str], date: str = None):
    """4. POST /users/{user_id}/tasks로 할 일 저장"""
    url = f"{SERVER_URL}/users/{user_id}/tasks"
    for text in tasks:
        payload = {"task_text": text}
        if date:
            payload["task_date"] = date
        print(f"    Saving task ({date or 'today'}): {text[:30]}...")
        requests.post(url, json=payload, headers=get_headers())

def get_context(user_id: str):
    """5. GET /users/{user_id}/context로 최근 저장 내용 조회"""
    url = f"{SERVER_URL}/users/{user_id}/context"
    print(f"[4] Fetching context for {user_id}...")
    response = requests.get(url, headers=get_headers())
    if response.status_code == 200:
        data = response.json()
        print("\n--- Current Context ---")
        print(f"User: {data.get('user', {}).get('user_name')}")
        print(f"Recent Diaries: {len(data.get('recent_diaries', []))}")
        print(f"Recent Tasks: {len(data.get('recent_tasks', []))}")
        return data
    else:
        print(f"    Error: {response.status_code} - {response.text}")
        return None

def main():
    # 0. Check API Keys
    if not OPENAI_API_KEY:
        print("Error: OPENAI_API_KEY is not set in .env file.")
        return

    # 대화 예시
    sample_text = """
    USER: 오늘 친구랑 같이 파이썬 공부를 했어. 생각보다 어렵지만 재미있더라! 
    내일 오후 3시에 도서관에서 다시 만나기로 했어. 
    그리고 저녁에 마트에 가서 우유랑 계란 사는 거 잊지 말아야지.
    """

    # 1. Initialize (Optional if user exists, but following the rules)
    # Note: If the user already exists, this might return 200 or 400 depending on server logic.
    # We use the USER_ID from env as a target if initialization fails or to check.
    target_user_id = initialize_user("조항주", 26, "개발자", "친절한 친구") or USER_ID

    # 2. Ingest Raw Text
    if ingest_raw_text(target_user_id, sample_text):
        
        # 3. Analyze with OpenAI
        analysis = analyze_with_openai(sample_text)
        
        # 4. Save Classified Items
        save_diaries(target_user_id, analysis.get("diaries", []))
        save_tasks(target_user_id, analysis.get("tasks", []))
        
        # 5. Final Check
        get_context(target_user_id)

if __name__ == "__main__":
    main()
