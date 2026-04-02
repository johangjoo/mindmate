import json
import os
import random
import time
import subprocess
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

# 시뮬레이션 전용 메모리 파일 경로 설정 (실제 데이터와 분리)
VIRTUAL_MEMORY_FILE = "data/memory_virtual.json"
os.environ["MEMORY_FILE"] = VIRTUAL_MEMORY_FILE

# app 임포트는 환경 변수 설정 이후에 수행
from fastapi.testclient import TestClient
from app.main import app
from app.memory_manager import get_memory_manager

def run_daily_test():
    client = TestClient(app)
    
    # 1. 임의의 사용자 프로필 풀
    users_pool = [
        {"name": "김철수", "age": 25, "job": "대학생", "persona": "활발하고 호기심 많은 친구"},
        {"name": "이영희", "age": 40, "job": "소프트웨어 엔지니어", "persona": "차분하고 논리적인 멘토"},
        {"name": "박지민", "age": 32, "job": "디자이너", "persona": "감수성이 풍부하고 친절한 조력자"},
        {"name": "최민수", "age": 55, "job": "퇴직 공무원", "persona": "경험이 많고 따뜻한 할아버지"}
    ]
    
    # 2. 임의의 메시지 풀
    messages_pool = [
        "오늘 날씨가 참 좋네!",
        "공부하기 너무 힘들다.",
        "맛있는 점심 메뉴 추천해줘.",
        "파이썬 코딩하는 법 알려줘.",
        "요즘 유행하는 노래가 뭐야?",
        "운동 가기 귀찮은데 어떡하지?",
        "새로운 취미를 갖고 싶어.",
        "잠이 안 올 때 좋은 방법 있어?",
        "오늘 하루도 수고했어.",
        "내일 계획 세우는 거 도와줘.",
        "오늘 읽은 책 내용이 너무 감동적이었어.",
        "가까운 여행지 추천해줄 수 있어?"
    ]

    # 임의로 사용자 한 명과 메시지 하나 선택
    user_profile = random.choice(users_pool)
    message = random.choice(messages_pool)
    
    print(f"[{datetime.now().isoformat()}] Starting daily test for: {user_profile['name']}")
    
    # 사용자 초기화
    client.post("/initialize", json=user_profile)
    
    # 채팅 요청 (재시도 로직 추가)
    print(f"Sending message: {message}")
    
    max_retries = 3
    for attempt in range(max_retries):
        try:
            response = client.post("/chat", json={
                "user_name": user_profile["name"],
                "message": message
            }, timeout=60.0)
            
            if response.status_code == 200:
                ai_res = response.json()["response"]
                print(f"AI Response: {ai_res[:100]}...")
                
                # 백그라운드 작업 대기
                print("Waiting for background analysis...")
                time.sleep(20) 
                
                # git 기록 남기기 (가상 데이터 파일만)
                commit_and_push()
                return
            elif response.status_code in [500, 503]:
                print(f"Attempt {attempt+1} failed: {response.text}. Retrying...")
                time.sleep(5 * (attempt + 1))
            else:
                print(f"Error: {response.status_code} - {response.text}")
                break
        except Exception as e:
            print(f"Attempt {attempt+1} exception: {e}. Retrying...")
            time.sleep(5 * (attempt + 1))
    
    print("Daily test failed after retries.")

def commit_and_push():
    try:
        # 변경사항 확인
        status = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout
        if VIRTUAL_MEMORY_FILE not in status:
            print(f"No changes to {VIRTUAL_MEMORY_FILE}.")
            return

        # git add, commit
        today = datetime.now().strftime("%Y-%m-%d")
        subprocess.run(["git", "add", VIRTUAL_MEMORY_FILE], check=True)
        subprocess.run(["git", "commit", "-m", f"Daily AI Chat Virtual Record - {today}"], check=True)
        
        print(f"Successfully committed virtual record for {today}.")
        
    except Exception as e:
        print(f"Git operation failed: {e}")

if __name__ == "__main__":
    run_daily_test()
