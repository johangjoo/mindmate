import json
import os
import random
import time
from fastapi.testclient import TestClient
from app.main import app

def run_actual_simulation():
    # Clean up memory.json for a fresh start
    if os.path.exists("data/memory.json"):
        os.remove("data/memory.json")

    client = TestClient(app)
    
    users = [
        {
            "name": "김철수",
            "age": 25,
            "job": "대학생",
            "persona": "활발하고 호기심 많은 친구"
        },
        {
            "name": "이영희",
            "age": 40,
            "job": "소프트웨어 엔지니어",
            "persona": "차분하고 논리적인 멘토"
        }
    ]
    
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
        "내일 계획 세우는 거 도와줘."
    ]

    simulation_results = []

    # NO MOCKING: Using real Gemini API
    for user_profile in users:
        print(f"Simulating for user: {user_profile['name']}")
        
        # Initialize user
        client.post("/initialize", json=user_profile)
        
        user_data = {
            "profile": user_profile,
            "conversations": []
        }
        
        # 3 conversations for quick test with real API
        msgs = random.sample(messages_pool, 3)
        
        for i, msg in enumerate(msgs):
            print(f"  Conversation {i+1}/10: {msg}")
            response = client.post("/chat", json={
                "user_name": user_profile["name"],
                "message": msg
            })
            if response.status_code == 200:
                ai_res = response.json()["response"]
                user_data["conversations"].append({
                    "user_msg": msg,
                    "ai_res": ai_res
                })
                print(f"    AI: {ai_res[:50]}...")
            else:
                print(f"    Error: {response.status_code} - {response.text}")
            
            # Small delay to allow background task to process and avoid rate limits
            time.sleep(2)
        
        simulation_results.append(user_data)

    # Save all results
    output_file = "data/simulation_results.json"
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(simulation_results, f, indent=4, ensure_ascii=False)
    
    if os.path.exists("data/memory.json"):
        with open("data/memory.json", "r", encoding="utf-8") as f:
            final_mem = json.load(f)
            print("\nFinal data/memory.json users:", list(final_mem.get("users", {}).keys()))

    print(f"\nSimulation complete! Results saved to {output_file}")

if __name__ == "__main__":
    run_actual_simulation()
