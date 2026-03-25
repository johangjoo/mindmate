"""Realtime API가 호출할 로컬 도구와 실행 함수를 모아둔 모듈."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable, Dict

# 함수 이름과 실제 파이썬 함수를 연결해 두는 등록표이다.
_registry: Dict[str, Callable[..., Any]] = {}


def register(name: str) -> Callable:
    """도구 이름으로 실행 함수를 등록하는 데코레이터."""
    def decorator(fn: Callable) -> Callable:
        _registry[name] = fn
        return fn
    return decorator


# 모델에게 "이 프로젝트에서 어떤 도구를 쓸 수 있는지" 알려주는 설명서다.
# 여기 적힌 이름, 인자 구조, 설명을 보고 모델이 function call을 만든다.
TOOL_DEFINITIONS: list[dict] = [
    {
        "type": "function",
        "name": "get_sensor_data",
        "description": "Read current sensor values such as temperature, humidity, or light.",
        "parameters": {
            "type": "object",
            "properties": {
                "sensor_type": {
                    "type": "string",
                    "enum": ["temperature", "humidity", "light", "all"],
                    "description": "Which sensor value to read.",
                },
            },
            "required": ["sensor_type"],
        },
    },
    {
        "type": "function",
        "name": "save_conversation_memory",
        "description": "Save an important fact from the conversation into long-term memory.",
        "parameters": {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "description": "Memory category such as preference, schedule, profile, or event.",
                },
                "normalized_fact": {
                    "type": "string",
                    "description": "A normalized fact sentence to store.",
                },
                "keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Keywords used for later search.",
                },
                "confidence": {
                    "type": "number",
                    "description": "Confidence score from 0.0 to 1.0.",
                },
            },
            "required": ["category", "normalized_fact"],
        },
    },
    {
        "type": "function",
        "name": "get_conversation_history",
        "description": "Search stored conversation memories by keyword.",
        "parameters": {
            "type": "object",
            "properties": {
                "keyword": {
                    "type": "string",
                    "description": "Keyword to search for.",
                },
                "category": {
                    "type": "string",
                    "description": "Optional category filter.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of results to return.",
                    "default": 5,
                },
            },
            "required": ["keyword"],
        },
    },
    {
        "type": "function",
        "name": "get_current_time",
        "description": "Return the current local date and time.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "get_weather",
        "description": "Return weather information for a given location.",
        "parameters": {
            "type": "object",
            "properties": {
                "location": {
                    "type": "string",
                    "description": "Location name such as Seoul or Busan.",
                },
            },
            "required": ["location"],
        },
    },
]


# 아래부터는 실제로 실행되는 도구 함수들이다.
@register("get_sensor_data")
def get_sensor_data(sensor_type: str = "all") -> dict:
    """센서 정보를 돌려준다.

    현재는 하드웨어가 연결되지 않은 상태를 가정한 예시 값만 반환한다.
    """
    mock_data = {
        "temperature": 22.5,
        "humidity": 55.0,
        "light": 320,
        "timestamp": datetime.now().isoformat(),
    }
    if sensor_type == "all":
        return {"ok": True, "data": mock_data}
    if sensor_type in mock_data:
        return {"ok": True, "data": {sensor_type: mock_data[sensor_type]}}
    return {"ok": False, "message": f"Unknown sensor type: {sensor_type}"}


@register("save_conversation_memory")
def save_conversation_memory(
    category: str,
    content: str,
    keywords: list[str] | None = None,
) -> dict:
    """대화에서 중요한 내용을 장기기억 DB에 저장한다."""
    try:
        try:
            from .db.db_helper import save_long_term_memory
            from .config import DEFAULT_USER_ID
        except ImportError:
            from db.db_helper import save_long_term_memory
            from config import DEFAULT_USER_ID
        # 기본 사용자 ID 기준으로 기억을 저장한다.
        result = save_long_term_memory(
            user_id=DEFAULT_USER_ID,
            category=category,
            content=content,
            keywords=keywords or [],
        )
        return {"ok": True, "memory_id": result}
    except Exception as exc:
        print(f"[FUNC_CALL] save_conversation_memory error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_conversation_history")
def get_conversation_history(
    keyword: str,
    category: str | None = None,
    limit: int = 5,
) -> dict:
    """키워드로 과거 기억을 검색한다."""
    try:
        try:
            from .db.db_helper import search_long_term_memory
            from .config import DEFAULT_USER_ID
        except ImportError:
            from db.db_helper import search_long_term_memory
            from config import DEFAULT_USER_ID
        results = search_long_term_memory(
            user_id=DEFAULT_USER_ID,
            keyword=keyword,
            category=category,
            limit=limit,
        )
        return {"ok": True, "results": results}
    except Exception as exc:
        print(f"[FUNC_CALL] get_conversation_history error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_current_time")
def get_current_time() -> dict:
    """현재 날짜와 시간을 반환한다."""
    now = datetime.now()
    return {
        "ok": True,
        "datetime": now.strftime("%Y-%m-%d %H:%M"),
        "iso": now.isoformat(),
        "weekday": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][now.weekday()],
    }


@register("get_weather")
def get_weather(location: str) -> dict:
    """날씨 정보를 반환한다.

    현재는 실제 API를 호출하지 않고 예시 값만 돌려준다.
    """
    return {
        "ok": True,
        "location": location,
        "weather": "clear",
        "temperature": "18C",
        "humidity": "50%",
        "note": "Placeholder weather data until a real API is connected.",
    }


def execute(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """도구 이름으로 등록된 함수를 찾아 실행한다."""
    fn = _registry.get(name)
    if fn is None:
        print(f"[FUNC_CALL] Unknown tool: {name}")
        return {"ok": False, "message": f"Unknown tool: {name}"}

    try:
        print(f"[FUNC_CALL] Execute: {name}({arguments})")
        result = fn(**arguments)
        print(f"[FUNC_CALL] Result: {result}")
        return result
    except Exception as exc:
        print(f"[FUNC_CALL] Execution error ({name}): {exc}")
        return {"ok": False, "message": f"Execution failed: {exc}"}
