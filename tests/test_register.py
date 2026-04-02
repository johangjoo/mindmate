import json
import os
import asyncio
from app.memory_manager import MemoryManager
from datetime import datetime

async def test_manual_registration():
    # 1. MemoryManager 초기화 (기존 data/memory.json 사용)
    memory = MemoryManager("data/memory.json")
    
    # 2. 사용자 초기화
    profile = {
        "name": "테스트 사용자",
        "age": 25,
        "job": "학생",
        "persona": "친절하고 똑똑한 친구"
    }
    await memory.initialize_user(profile)
    print(f"사용자 초기화 완료: {profile['name']}")
    
    # 3. 임의의 대화 데이터 생성
    conversations = [
        {"user": "안녕, 오늘 할 일이 뭐야?", "ai": "안녕하세요! 오늘은 '파이썬 공부하기'와 '운동하기'가 계획되어 있어요."},
        {"user": "고마워, 이따가 저녁에 다시 물어볼게.", "ai": "네, 알겠습니다! 즐거운 오후 보내세요."}
    ]
    
    # 4. 대화 등록
    for conv in conversations:
        raw_text = f"User: {conv['user']}\nAI: {conv['ai']}"
        summary = f"사용자가 오늘 할 일을 물어봤고, AI가 답변함. ({conv['user'][:10]}...)"
        tasks = ["파이썬 공부하기", "운동하기"] if "할 일" in conv['user'] else []
        
        await memory.add_chat_record(profile["name"], raw_text, summary, tasks)
        print(f"대화 등록 완료: {raw_text[:30]}...")

    # 5. 결과 확인
    with open("data/memory.json", "r", encoding="utf-8") as f:
        data = json.load(f)
        
    print("\n--- data/memory.json 결과 ---")
    user_data = data.get("users", {}).get(profile["name"], {})
    print(f"등록된 대화 수: {len(user_data.get('core_index', []))}")
    print(f"최근 요약: {await memory.get_last_summary(profile['name'])}")

if __name__ == "__main__":
    asyncio.run(test_manual_registration())
