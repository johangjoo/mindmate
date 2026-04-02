from __future__ import annotations

from typing import Any

from app.tools.base import BaseTool


class MemoryTool(BaseTool):
    """기억 저장/조회 Tool의 최소 스텁 구현."""

    name = "memory"

    def __init__(self) -> None:
        self._items: list[dict[str, str]] = []

    def execute(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        if action == "save":
            item = {
                "memory_id": str(payload.get("memory_id", f"memory-{len(self._items) + 1:03d}")),
                "topic": str(payload.get("topic", "preference")),
                "content": str(payload.get("content", "사용자는 따뜻한 대화를 선호함")),
            }
            self._items.append(item)
            return {"ok": True, "message": "기억이 저장되었습니다.", "data": item}

        if action == "search":
            keyword = str(payload.get("keyword", "")).lower()
            matches = [
                item
                for item in self._items
                if keyword in item["topic"].lower() or keyword in item["content"].lower()
            ]
            return {"ok": True, "message": "기억 검색 결과입니다.", "data": matches}

        return {"ok": False, "message": "지원하지 않는 기억 작업입니다.", "data": {}}
