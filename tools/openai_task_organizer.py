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

from datetime import datetime, timedelta
import calendar

def analyze_with_openai(text: str, base_date: str = None) -> Dict[str, List[str]]:
    """GPT-5.4를 사용하여 텍스트를 Diary와 Task로 정밀 분석 및 분류.
    base_date를 기준으로 '이번 주', '이번 달' 등의 상대 날짜를 계산함.
    """
    print(f"[3] Analyzing text with GPT-5.4 (Base Date: {base_date or 'today'})...")
    
    # 날짜 계산 로직
    if base_date:
        try:
            dt = datetime.strptime(base_date, "%Y-%m-%d")
            # 이번 주 일요일 계산 (월요일=0, 일요일=6)
            days_until_sunday = 6 - dt.weekday()
            this_sunday = (dt + timedelta(days=days_until_sunday)).strftime("%Y-%m-%d")
            # 이번 달 마지막 날 계산
            last_day = calendar.monthrange(dt.year, dt.month)[1]
            this_month_end = dt.replace(day=last_day).strftime("%Y-%m-%d")
            
            date_context = f"\n기준 날짜: {base_date}\n- 이번 주 일요일: {this_sunday}\n- 이번 달 말일: {this_month_end}"
        except Exception:
            date_context = f"\n기준 날짜: {base_date}"
    else:
        date_context = ""

    prompt = f"""
    당신은 사용자의 발화를 분석하여 실행 가능한 인사이트를 도출하는 고급 에이전트입니다.
    아래 대화 내용을 분석해서 1) 완료된 경험(Diary)과 2) 미래의 계획/준비사항(Task)을 논리적으로 분리하세요.
    {date_context}

    [목표 - Diary (완료된 상태)]
    - 이미 발생한 행동, 경험, 정서적 상태를 핵심 위주로 아주 간결하게 추출.
    - 불필요한 수식어를 제거한 고압축 요약 (문장당 10~20자).
    - 예: "파이썬 기초 학습 완료", "친구와 저녁 식사"
    
    [목표 - Task (미래의 에이전트 행동)]
    - 앞으로 수행해야 할 모든 일정, 마감, 약속, 준비 사항을 추출.
    - **날짜/시간 작성 규칙**:
        1. 모든 Task 앞에 `[YYYY-MM-DD]` 또는 `[YYYY-MM-DD HH:MM]` 형식의 태그를 반드시 붙이세요.
        2. 구체적인 시각이 언급된 경우 (예: "8시에", "오후 3시") 반드시 `[YYYY-MM-DD HH:MM]` 형식을 사용하세요. 오전/오후를 24시간제로 변환하세요.
        3. 시각이 언급되지 않은 경우 `[YYYY-MM-DD]` 형식만 사용하세요.
        4. 구체적인 날짜가 언급되면 그 날짜를 사용하세요.
        5. "이번 주" 또는 "이번 주말" 등 주 단위 계획은 **해당 주의 일요일** 날짜를 사용하세요.
        6. "이번 달" 또는 "월말까지" 등 월 단위 계획은 **해당 달의 마지막 날** 날짜를 사용하세요.
        7. 날짜를 알 수 없는 경우 기준 날짜({base_date or '오늘'})를 사용하세요.
    - 시간적 우선순위에 따라 논리적으로 정렬.
    - 액션 아이템이 없다면 `[]` 반환.

    [출력 스펙 - JSON]
    {{
        "diaries": ["압축 요약1", "압축 요약2"],
        "tasks": ["[YYYY-MM-DD HH:MM] 시각 있는 일정", "[YYYY-MM-DD] 시각 없는 일정"]
    }}
    
    분석할 대화 데이터:
    {text}
    """
    
    try:
        # Optimized for high-performance agentic analysis using GPT-5.4
        response = client.chat.completions.create(
            model="gpt-5.4",
            messages=[
                {"role": "system", "content": "You are a frontier-grade professional agentic analysis module using GPT-5.4, optimized for precise task and diary classification."},
                {"role": "user", "content": prompt}
            ],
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
        response = requests.post(url, json=payload, headers=get_headers())
        if response.status_code != 200:
            print(f"    Error saving diary: {response.status_code} - {response.text}")

import re

def save_tasks(user_id: str, tasks: List[str], date: str = None):
    """4. POST /users/{user_id}/tasks로 할 일 저장.
    Task 텍스트 앞의 [YYYY-MM-DD]를 추출하여 실제 task_date로 사용하고,
    저장할 때는 해당 접두사를 제거함.
    """
    url = f"{SERVER_URL}/users/{user_id}/tasks"
    for text in tasks:
        # [YYYY-MM-DD HH:MM] 또는 [YYYY-MM-DD] 패턴 추출
        match = re.match(r"\[(\d{4}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}))?\]\s*(.*)", text)
        if match:
            task_date = match.group(1)
            task_time = match.group(2)  # 시각 있으면 "HH:MM", 없으면 None
            content = match.group(3).strip()
            display_text = f"{task_time} {content}" if task_time else content
        else:
            task_date = date
            display_text = text.strip()

        payload = {
            "task_text": display_text,
            "task_date": task_date,
        }

        time_label = f" {task_time}" if match and task_time else ""
        print(f"    Saving task ({task_date}{time_label}): {display_text[:40]}...")
        response = requests.post(url, json=payload, headers=get_headers())
        if response.status_code != 200:
            print(f"    Error saving task: {response.status_code} - {response.text}")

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
