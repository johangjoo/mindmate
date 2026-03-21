from __future__ import annotations

from app.tools.base import BaseTool


class ToolRegistry:
    """수업 프로젝트용으로 단순화한 Tool 레지스트리."""

    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        self._tools[tool.name] = tool

    def get(self, tool_name: str) -> BaseTool | None:
        return self._tools.get(tool_name)

    def list_names(self) -> list[str]:
        return sorted(self._tools.keys())
