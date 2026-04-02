from __future__ import annotations

from typing import Any

from app.tools.base import BaseTool


class EmotionTool(BaseTool):
    """감정/스트레스 분석 Tool의 최소 스텁 구현."""

    name = "emotion"

    def execute(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        if action != "analyze":
            return {"ok": False, "message": "지원하지 않는 감정 작업입니다.", "data": {}}

        text = str(payload.get("text", ""))
        lower_text = text.lower()
        if "힘들" in text or "stress" in lower_text:
            analysis = {
                "emotion": "tired",
                "stress_level": "high",
                "confidence": 0.82,
                "note": "사용자가 피로감과 스트레스를 호소하는 것으로 보입니다.",
            }
        else:
            analysis = {
                "emotion": "calm",
                "stress_level": "low",
                "confidence": 0.74,
                "note": "데모 규칙 기준으로 비교적 안정적인 상태입니다.",
            }

        return {"ok": True, "message": "감정 분석 스텁 결과입니다.", "data": analysis}
