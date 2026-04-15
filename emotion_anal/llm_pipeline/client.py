from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Dict, List
from urllib import error, request


# 외부 의존성 없이 `.env` 한 장만 읽어 간단히 환경 변수를 주입한다.
# 이미 셸에 설정된 값은 덮어쓰지 않고 그대로 둔다.
def load_simple_dotenv(path: str = ".env") -> None:
    if not os.path.exists(path):
        return

    with open(path, "r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip("'").strip('"')
            os.environ.setdefault(key, value)


@dataclass(slots=True)
class LLMConfig:
    # API 호출에 필요한 최소 설정만 따로 묶어 둔다.
    api_key: str
    model: str
    base_url: str = "https://api.openai.com/v1"
    timeout_seconds: int = 60

    @classmethod
    def from_env(cls) -> "LLMConfig":
        # 실행 전에 `.env`를 한 번 읽어 두면 로컬 실험이 편해진다.
        load_simple_dotenv()

        # OpenAI 전용 이름과 범용 LLM 이름을 모두 허용해 연동 대상을 넓힌다.
        api_key = (
            os.getenv("LLM_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or ""
        ).strip()
        model = (
            os.getenv("LLM_MODEL")
            or os.getenv("OPENAI_MODEL")
            or "gpt-4.1-mini"
        ).strip()
        base_url = (
            os.getenv("LLM_API_BASE_URL")
            or os.getenv("OPENAI_BASE_URL")
            or "https://api.openai.com/v1"
        ).strip().rstrip("/")
        try:
            timeout_seconds = int(os.getenv("LLM_API_TIMEOUT", "60"))
        except ValueError as exc:
            raise ValueError("LLM_API_TIMEOUT은 정수여야 함.") from exc

        if not api_key:
            # 키가 없으면 네트워크 호출 전에 바로 실패시키는 편이 원인 파악이 쉽다.
            raise ValueError("LLM_API_KEY 또는 OPENAI_API_KEY 환경 변수가 필요함.")

        return cls(
            api_key=api_key,
            model=model,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
        )


class OpenAICompatibleClient:
    def __init__(self, config: LLMConfig) -> None:
        # 실제 HTTP 호출은 이 클라이언트가 담당한다.
        self.config = config

    def create_chat_completion(self, messages: List[Dict[str, str]]) -> str:
        # 현재 파이프라인은 "JSON만 반환"하는 단일 채팅 생성에 맞춰 단순화했다.
        payload: Dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }

        # urllib를 사용해 추가 SDK 없이도 OpenAI 호환 API를 바로 호출할 수 있게 한다.
        body = json.dumps(payload).encode("utf-8")
        req = request.Request(
            url=f"{self.config.base_url}/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.api_key}",
            },
            method="POST",
        )

        try:
            # 정상 응답이면 본문을 JSON으로 다시 파싱한다.
            with request.urlopen(req, timeout=self.config.timeout_seconds) as response:
                response_payload = json.loads(response.read().decode("utf-8"))
        except error.HTTPError as exc:
            # 서버가 돌려준 에러 본문까지 같이 보여 주면 디버깅이 쉽다.
            detail = exc.read().decode("utf-8", errors="ignore")
            raise RuntimeError(f"LLM API 호출 실패: HTTP {exc.code} - {detail}") from exc
        except error.URLError as exc:
            raise RuntimeError(f"LLM API 연결 실패: {exc.reason}") from exc
        except json.JSONDecodeError as exc:
            raise RuntimeError("LLM API 응답이 JSON 형식이 아님.") from exc

        try:
            # Chat Completions의 표준 위치에서 실제 모델 응답 문자열만 꺼낸다.
            return response_payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("LLM API 응답에서 message.content를 찾지 못함.") from exc
