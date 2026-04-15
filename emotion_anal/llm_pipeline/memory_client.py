from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any
from urllib import error, parse, request

from emotion_anal.llm_pipeline.client import load_simple_dotenv


@dataclass(slots=True)
class MemoryServerConfig:
    # 메모리 서버 조회에 필요한 최소 설정이다.
    base_url: str
    user_id: str
    timeout_seconds: int = 10

    @classmethod
    def from_env(cls) -> "MemoryServerConfig":
        load_simple_dotenv()

        base_url = os.getenv("MINDMATE_SERVER_URL", "").strip().rstrip("/")
        user_id = os.getenv("MINDMATE_USER_ID", "").strip()
        try:
            timeout_seconds = int(os.getenv("MINDMATE_SERVER_TIMEOUT", "10"))
        except ValueError as exc:
            raise ValueError("MINDMATE_SERVER_TIMEOUT은 정수여야 함.") from exc

        if not base_url:
            raise ValueError("MINDMATE_SERVER_URL 환경 변수가 필요함.")
        if not user_id:
            raise ValueError("MINDMATE_USER_ID 환경 변수가 필요함.")

        return cls(
            base_url=base_url,
            user_id=user_id,
            timeout_seconds=timeout_seconds,
        )


def resolve_memory_server_config(
    *,
    server_base_url: str | None = None,
    user_id: str | None = None,
) -> MemoryServerConfig:
    env_config = MemoryServerConfig.from_env()
    resolved_base_url = (server_base_url or env_config.base_url).rstrip("/")
    resolved_user_id = user_id or env_config.user_id

    if not resolved_base_url:
        raise ValueError("메모리 서버 base_url을 확인할 수 없음.")
    if not resolved_user_id:
        raise ValueError("메모리 서버 user_id를 확인할 수 없음.")

    return MemoryServerConfig(
        base_url=resolved_base_url,
        user_id=resolved_user_id,
        timeout_seconds=env_config.timeout_seconds,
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

    def create_emotion_analysis(
        self,
        *,
        period_type: str,
        period_key: str,
        summary: str,
        emotion_overview: str,
        actions: str | None,
    ) -> dict[str, Any]:
        payload = {
            "period_type": period_type,
            "period_key": period_key,
            "summary": summary,
            "emotion_overview": emotion_overview,
            "actions": actions,
        }
        return self._post_json(
            f"{self.config.base_url}/users/{self.config.user_id}/emotion-analyses",
            payload,
        )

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

        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            raise RuntimeError("메모리 서버 조회 응답이 JSON 형식이 아님.") from exc

    def _post_json(self, url: str, payload: dict[str, object]) -> dict[str, Any]:
        data = json.dumps(payload).encode("utf-8")
        req = request.Request(
            url=url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "MindmateLLMPipeline/1.0",
            },
            method="POST",
        )

        try:
            with request.urlopen(req, timeout=self.config.timeout_seconds) as response:
                body = response.read().decode("utf-8")
        except error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"메모리 서버 저장 실패: HTTP {exc.code} - {detail}") from exc
        except error.URLError as exc:
            raise RuntimeError(f"메모리 서버 연결 실패: {exc.reason}") from exc

        try:
            result = json.loads(body)
        except json.JSONDecodeError as exc:
            raise RuntimeError("메모리 서버 저장 응답이 JSON 형식이 아님.") from exc
        if not isinstance(result, dict):
            raise RuntimeError("메모리 서버가 객체 형식이 아닌 JSON 응답을 반환함.")
        return result
