import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, MagicMock
import os

# Set dummy environment variables
os.environ["REDIS_HOST"] = "localhost"
os.environ["MONGO_URI"] = "mongodb://localhost:27017"

# Mock redis and motor before importing the app
with patch("redis.Redis") as mock_redis_class, \
     patch("motor.motor_asyncio.AsyncIOMotorClient") as mock_mongo_class:
    
    # Configure mock redis
    mock_redis = MagicMock()
    mock_redis_class.return_value = mock_redis
    
    # Configure mock mongo
    mock_mongo = MagicMock()
    mock_mongo_class.return_value = mock_mongo
    
    from app.main import app

client = TestClient(app)

def test_health_check():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

@patch("app.main.REDIS_CLIENT")
def test_chat_endpoint(mock_redis):
    # Setup mock return values for Redis
    mock_redis.lrange.return_value = ["User: hello", "AI: hi"]
    mock_redis.rpush.return_value = None
    mock_redis.ltrim.return_value = None
    mock_redis.expire.return_value = None
    
    payload = {
        "user_id": "test_user",
        "message": "hello again"
    }
    
    # We want to check if the background task is executed
    with patch("app.main.extract_and_store_ltm") as mock_ltm:
        response = client.post("/chat", json=payload)
        
        assert response.status_code == 200
        data = response.json()
        assert data["user_id"] == "test_user"
        assert "response" in data
        
        # Verify Redis interactions
        mock_redis.rpush.assert_called()
        mock_redis.ltrim.assert_called_with(f"stm:test_user", -20, -1)
        mock_redis.expire.assert_called_with(f"stm:test_user", 3600)
        
        # Verify background task was called
        mock_ltm.assert_called()

def test_chat_invalid_payload():
    response = client.post("/chat", json={"message": "missing user_id"})
    assert response.status_code == 422 # Validation Error
