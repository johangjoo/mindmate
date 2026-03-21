from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BaseTool(ABC):
    """모든 Tool이 따라야 하는 가장 단순한 인터페이스."""

    name: str

    @abstractmethod
    def execute(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """action과 payload를 받아 데모 결과를 반환한다."""
