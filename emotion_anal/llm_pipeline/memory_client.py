from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any
from urllib import error, parse, request


@dataclass(slots=True)
class MemoryServerConfig:
    # 메모리 서버 조회에 필요한 최소 설정이다.
    base_url: str
    user_id: str
    timeout_seconds: int = 10

    @classmethod
    def from_env(cls) -> "MemoryServerConfig":
        base_url = os.getenv("MINDMATE_SERVER_URL", "").strip().rstrip("/")
        user_id = os.getenv("MINDMATE_USER_ID", "").strip()
        timeout_seconds = int(os.getenv("MINDMATE_SERVER_TIMEOUT", "10"))

        if not base_url:
            raise ValueError("MINDMATE_SERVER_URL 환경 변수가 필요함.")
        if not user_id:
            raise ValueError("MINDMATE_USER_ID 환경 변수가 필요함.")

        return cls(
            base_url=base_url,
            user_id=user_id,
            timeout_seconds=timeout_seconds,
        )


class MemoryServerClient:
    # 메모리 서버의 interactions API에서 전사문을 읽어온다.
    def __init__(self, config: MemoryServerConfig) -> None:
        self.config = config

    def fetch_interaction_text(self, *, interaction_date: str) -> str:
        query = parse.urlencode(
            {
                "interaction_date": interaction_date,
                "limit": 1,
            }
        )
        url = f"{self.config.base_url}/users/{self.config.user_id}/interactions?{query}"
        payload = self._get_json(url)

        if not isinstance(payload, list):
            raise RuntimeError("메모리 서버 interactions 응답이 배열 형식이 아님.")
        if not payload:
            raise RuntimeError(f"{interaction_date} 날짜의 전사문이 서버에 없음.")

        first_item = payload[0]
        if not isinstance(first_item, dict):
            raise RuntimeError("메모리 서버 interactions 응답 항목이 객체 형식이 아님.")

        conversation_text = str(first_item.get("conversation_text", "")).strip()
        if not conversation_text:
            raise RuntimeError(f"{interaction_date} 날짜의 conversation_text가 비어 있음.")
        return conversation_text

    def _get_json(self, url: str) -> Any:
        req = request.Request(
            url=url,
            headers={
                "Accept": "application/json",
                "User-Agent": "MindmateLLMPipeline/1.0",
            },
            method="GET",
        )

        try:
            with request.urlopen(req, timeout=self.config.timeout_seconds) as response:
                body = response.read().decode("utf-8")
        except error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"메모리 서버 조회 실패: HTTP {exc.code} - {detail}") from exc
        except error.URLError as exc:
            raise RuntimeError(f"메모리 서버 연결 실패: {exc.reason}") from exc

        return json.loads(body)
