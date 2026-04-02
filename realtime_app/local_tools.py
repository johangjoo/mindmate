"""프로필, 대화 요약, 원문 메시지 저장을 위한 로컬 도구 모음.

이 파일은 Realtime 모델이 직접 호출할 수 있는 함수 목록을 정의한다.
기존 SQLite 대신 공유 FileMemoryManager(memory.json)를 사용하도록 수정되었습니다.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen
import os
import sys
from pathlib import Path

# 부모 디렉토리의 app 패키지를 가져오기 위해 경로 추가
sys.path.append(str(Path(__file__).resolve().parent.parent))
from app.memory_manager import get_memory_manager

# 메모리 관리자 인스턴스 생성
memory = get_memory_manager()

# 도구 이름과 실제 파이썬 함수를 연결해 두는 간단한 등록표다.
_registry: dict[str, Callable[..., Any]] = {}

def register(name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        _registry[name] = fn
        return fn
    return decorator

_USER_ID_PROPERTY = {
    "type": "string",
    "description": "앱에서 사용하는 사용자 이름(ID)다. 예: '김철수'",
}

# (TOOL_DEFINITIONS는 기존과 동일하게 유지하여 모델과의 호환성 유지)
TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "upsert_user_profile",
        "description": "사용자 프로필을 새로 만들거나 기존 내용을 갱신한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": _USER_ID_PROPERTY,
                "name": {"type": "string"},
                "age": {"type": "integer"},
                "job": {"type": "string"},
                "persona": {"type": "string"},
            },
        },
    },
    {
        "type": "function",
        "name": "save_raw_message",
        "description": "원문 대화 한 줄을 저장한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": _USER_ID_PROPERTY,
                "role": {"type": "string", "enum": ["user", "assistant"]},
                "content": {"type": "string"},
                "interaction_id": {"type": "string"},
            },
            "required": ["role", "content"],
        },
    },
    {
        "type": "function",
        "name": "save_conversation_summary",
        "description": "대화 요약을 저장한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": _USER_ID_PROPERTY,
                "summary_text": {"type": "string"},
                "tasks": {"type": "array", "items": {"type": "string"}},
                "interaction_id": {"type": "string"},
            },
            "required": ["summary_text"],
        },
    },
    {
        "type": "function",
        "name": "get_user_conversation_context",
        "description": "사용자의 최근 대화 맥락을 가져온다.",
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": _USER_ID_PROPERTY,
            },
        },
    },
    {
        "type": "function",
        "name": "get_current_time",
        "description": "현재 날짜와 시간을 반환한다.",
        "parameters": {"type": "object", "properties": {}},
    },
]

# 비동기 함수를 동기적으로 실행하기 위한 헬퍼
def run_async(coro):
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)

@register("upsert_user_profile")
def upsert_user_profile(user_id: str | None = None, **kwargs) -> dict[str, Any]:
    user_name = user_id or "default_user"
    profile = {"name": user_name, **kwargs}
    run_async(memory.initialize_user(profile))
    return {"ok": True, "message": f"User {user_name} initialized."}

@register("save_raw_message")
def save_raw_message(role: str, content: str, user_id: str | None = None, interaction_id: str | None = None) -> dict[str, Any]:
    user_name = user_id or "default_user"
    run_async(memory.save_raw_message(user_name, role, content, interaction_id))
    return {"ok": True}

@register("save_conversation_summary")
def save_conversation_summary(summary_text: str, user_id: str | None = None, tasks: list[str] | None = None, interaction_id: str | None = None) -> dict[str, Any]:
    user_name = user_id or "default_user"
    run_async(memory.save_conversation_summary(user_name, summary_text, interaction_id, tasks))
    return {"ok": True}

@register("get_user_conversation_context")
def get_user_conversation_context(user_id: str | None = None) -> dict[str, Any]:
    user_name = user_id or "default_user"
    profile = run_async(memory.get_user_profile(user_name))
    summaries = run_async(memory.get_recent_summaries(user_name, limit=3))
    messages = run_async(memory.get_recent_messages(user_name, limit=5))
    return {
        "ok": True,
        "context": {
            "profile": profile,
            "recent_summaries": summaries,
            "recent_messages": messages
        }
    }

@register("get_current_time")
def get_current_time() -> dict[str, Any]:
    now = datetime.now()
    return {"ok": True, "datetime": now.strftime("%Y-%m-%d %H:%M")}

def execute(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    fn = _registry.get(name)
    if fn is None: return {"ok": False, "message": f"Unknown tool: {name}"}
    try:
        print(f"[FUNC_CALL] Execute: {name}({arguments})")
        return fn(**arguments)
    except Exception as exc:
        print(f"[FUNC_CALL] Error: {exc}")
        return {"ok": False, "message": str(exc)}
