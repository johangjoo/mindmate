from __future__ import annotations

from typing import Any

from app.tools.base import BaseTool


class ScheduleTool(BaseTool):
    """일정 관리 Tool의 최소 스텁 구현."""

    name = "schedule"

    def __init__(self) -> None:
        self._items: list[dict[str, str]] = []

    def execute(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        if action == "add":
            item = {
                "schedule_id": str(payload.get("schedule_id", f"schedule-{len(self._items) + 1:03d}")),
                "title": str(payload.get("title", "캡스톤 회의")),
                "date": str(payload.get("date", "2026-03-25 14:00")),
                "note": str(payload.get("note", "회의실 A")),
            }
            self._items.append(item)
            return {"ok": True, "message": "일정이 추가되었습니다.", "data": item}

        if action == "list":
            return {"ok": True, "message": "일정 목록입니다.", "data": list(self._items)}

        if action == "delete":
            schedule_id = str(payload.get("schedule_id", ""))
            before = len(self._items)
            self._items = [item for item in self._items if item["schedule_id"] != schedule_id]
            deleted = len(self._items) < before
            return {"ok": deleted, "message": "일정 삭제 결과입니다.", "data": {"deleted": deleted}}

        return {"ok": False, "message": "지원하지 않는 일정 작업입니다.", "data": {}}
