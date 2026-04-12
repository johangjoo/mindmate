import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, MagicMock
import os
import json

# 테스트용 환경 변수 설정
os.environ["GOOGLE_API_KEY"] = "test_api_key"

# 테스트용 memory.json 경로 설정 (테스트 후 삭제)
TEST_MEMORY_FILE = "data/test_memory.json"

@pytest.fixture(autouse=True)
def setup_test_memory():
    # 테스트 시작 전 초기화
    if os.path.exists(TEST_MEMORY_FILE):
        os.remove(TEST_MEMORY_FILE)
    
    # app.main의 memory 인스턴스가 TEST_MEMORY_FILE을 사용하도록 패치
    with patch("app.main.memory") as mock_memory:
        from app.memory_manager import FileMemoryManager
        real_memory = FileMemoryManager(TEST_MEMORY_FILE)
        mock_memory.initialize_user = real_memory.initialize_user
        mock_memory.get_user_profile = real_memory.get_user_profile
        mock_memory.get_last_summary = real_memory.get_last_summary
        mock_memory.add_chat_record = real_memory.add_chat_record
        mock_memory.get_all_data = real_memory.get_all_data
        mock_memory.update_all_data = real_memory.update_all_data
        mock_memory.get_recent_summaries = real_memory.get_recent_summaries
        mock_memory.get_recent_messages = real_memory.get_recent_messages
        yield
    
    # 테스트 종료 후 파일 삭제
    if os.path.exists(TEST_MEMORY_FILE):
        os.remove(TEST_MEMORY_FILE)

# ... (기존 테스트 코드들)

def test_memory_load_save():
    # 1. 초기 상태 확인 (비어있어야 함)
    response = client.get("/memory")
    assert response.status_code == 200
    assert response.json() == {"users": {}}
    
    # 2. 데이터 저장 (POST /memory)
    test_data = {
        "users": {
            "테스트": {
                "user_profile": {"name": "테스트", "age": 20, "job": "학생", "persona": "봇"},
                "core_index": [],
                "data_store": {"tasks": {}, "summaries": {}, "raw_texts": {}, "metadata": {}}
            }
        }
    }
    response = client.post("/memory", json=test_data)
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    
    # 3. 데이터 불러오기 (GET /load) - 에일리어스 확인
    response = client.get("/load")
    assert response.status_code == 200
    assert response.json() == test_data
    
    # 4. 다른 에일리어스로 저장 (POST /save)
    updated_data = {"users": {"새로운": {"user_profile": {"name": "새로운"}}}}
    response = client.post("/save", json=updated_data)
    assert response.status_code == 200
    
    # 5. 최종 확인 (GET /memory)
    response = client.get("/memory")
    assert response.json() == updated_data

# app 임포트는 패치 이후에 해야 함
from app.main import app
client = TestClient(app)

def test_health_check():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

def test_initialize_user():
    profile = {
        "name": "홍길동",
        "age": 30,
        "job": "개발자",
        "persona": "친절한 로봇"
    }
    response = client.post("/initialize", json=profile)
    assert response.status_code == 200
    assert response.json()["status"] == "initialized"
    assert response.json()["profile"] == profile

@patch("app.main.client.models.generate_content")
def test_chat_endpoint(mock_generate):
    # 1. 먼저 사용자 초기화
    profile = {
        "name": "홍길동",
        "age": 30,
        "job": "개발자",
        "persona": "친절한 로봇"
    }
    client.post("/initialize", json=profile)
    
    # 2. LLM 응답 모킹
    mock_response = MagicMock()
    mock_response.text = "안녕하세요! 무엇을 도와드릴까요?"
    mock_generate.return_value = mock_response
    
    # 3. 채팅 요청
    payload = {"user_name": "홍길동", "message": "안녕?"}
    response = client.post("/chat", json=payload)
    
    assert response.status_code == 200
    data = response.json()
    assert "response" in data
    assert data["response"] == "안녕하세요! 무엇을 도와드릴까요?"
    assert data["persona"] == "친절한 로봇"

def test_chat_without_initialize():
    # 초기화 없이 채팅 시도
    response = client.post("/chat", json={"user_name": "unknown", "message": "안녕?"})
    assert response.status_code == 400
    assert response.json()["detail"] == "User profile 'unknown' not initialized. Call /initialize first."

@patch("app.main.client.models.generate_content")
def test_chat_storage_integrity(mock_generate):
    # 1. 사용자 초기화
    profile = {"name": "테스터", "age": 20, "job": "학생", "persona": "쾌활함"}
    client.post("/initialize", json=profile)
    
    # 2. LLM 응답 모킹 (1번째: 채팅 답변, 2번째: 백그라운드 분석 결과)
    mock_chat_res = MagicMock()
    mock_chat_res.text = "응답입니다."
    
    mock_analysis_res = MagicMock()
    mock_analysis_res.text = '{"summary": "테스트 요약", "tasks": ["할일1"]}'
    
    mock_generate.side_effect = [mock_chat_res, mock_analysis_res]
    
    # 3. 채팅 요청
    user_msg = "오늘 날씨 어때?"
    client.post("/chat", json={"user_name": "테스터", "message": user_msg})
    
    # 4. JSON 파일 내용 직접 확인
    with open(TEST_MEMORY_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    
    # data["users"]["테스터"]["data_store"]["raw_texts"] 에 원문이 포함되어 있는지 확인
    user_data = data.get("users", {}).get("테스터", {})
    raw_texts = user_data.get("data_store", {}).get("raw_texts", {})
    assert len(raw_texts) > 0
    
    # 저장된 원문 중 사용자 메시지가 포함되어 있는지 확인
    # app/main.py:84 라인에서 "User: {request.message}\nAI: {ai_response}" 형태로 저장함
    found = False
    for content in raw_texts.values():
        if user_msg in content and "응답입니다." in content:
            found = True
            break
    
    assert found, f"원문 '{user_msg}'이(가) JSON 저장소에서 발견되지 않았습니다."
    print("\n[성공] 원문이 JSON 파일에 정상적으로 기록됨을 확인했습니다.")

def test_chat_invalid_payload():
    # 잘못된 필드명 (message 대신 text)
    response = client.post("/chat", json={"text": "안녕?"})
    assert response.status_code == 422 # Pydantic Validation Error
