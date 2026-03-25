from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib import request


class MemoryLLMClientError(RuntimeError):
    """LLM 응답을 안전하게 사용할 수 없을 때 발생한다."""


DEFAULT_CLAUDE_CANDIDATE_MODEL = "claude-haiku-4-5"
DEFAULT_CLAUDE_DEDUP_MODEL = "claude-haiku-4-5"
DEFAULT_OPENAI_CANDIDATE_MODEL = "gpt-5.4-mini"
DEFAULT_OPENAI_DEDUP_MODEL = "gpt-5.4-mini"
DEFAULT_MEMORY_CANDIDATE_PROMPT_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "prompts"
    / "memory-candidate-prompt-multiple.md"
)
DEFAULT_MEMORY_DEDUP_PROMPT_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "prompts"
    / "memory-dedup-update-prompt-multiple.md"
)


def _env_flag_is_true(name: str) -> bool:
    """환경변수의 TRUE/FALSE 문자열을 불리언으로 해석한다."""
    value = os.getenv(name, "")
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _strip_json_code_fence(text: str) -> str:
    """코드블록으로 감싼 JSON 응답이면 fence를 제거한다."""
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped

    lines = stripped.splitlines()
    if len(lines) < 3:
        return stripped

    first_line = lines[0].strip().lower()
    last_line = lines[-1].strip()
    if first_line not in {"```", "```json"} or last_line != "```":
        return stripped

    return "\n".join(lines[1:-1]).strip()


def _extract_json_text(text: str) -> str:
    """응답에서 실제 JSON 객체 부분만 최대한 안전하게 추출한다."""
    stripped = _strip_json_code_fence(text)
    if stripped.startswith("{") and stripped.endswith("}"):
        return stripped

    start = stripped.find("{")
    end = stripped.rfind("}")
    if start == -1 or end == -1 or start >= end:
        return stripped

    return stripped[start : end + 1].strip()


class HTTPJSONTransport(Protocol):
    async def post_json(
        self,
        *,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
    ) -> dict[str, Any]: ...


class MemoryLLMClient(Protocol):
    async def generate_memory_candidates(
        self,
        *,
        user_id: str,
        user_utterance: str,
        recent_context: list[str],
    ) -> dict[str, Any]: ...

    async def evaluate_memory_dedup(
        self,
        *,
        user_id: str,
        memory_candidates: list[dict[str, Any]],
        existing_memories: list[dict[str, Any]],
    ) -> dict[str, Any]: ...


class UrllibJSONTransport:
    """추가 의존성 없이 HTTP JSON POST를 보내기 위한 최소 비동기 래퍼."""

    async def post_json(
        self,
        *,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._post_json_blocking,
            url=url,
            headers=headers,
            payload=payload,
        )

    def _post_json_blocking(
        self,
        *,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        data = json.dumps(payload).encode("utf-8")
        req = request.Request(url=url, data=data, headers=headers, method="POST")
        with request.urlopen(req, timeout=60) as response:
            return json.loads(response.read().decode("utf-8"))


def _coerce_json_object(text: str) -> dict[str, Any]:
    # 모델 원문 응답을 디버그 출력한 뒤 JSON 객체로 강제 파싱한다.
    if _env_flag_is_true("MEMORY_LLM_DEBUG_RAW_RESPONSE"):
        print("\n[LLM 원문 응답]")
        print(text)

    try:
        payload = json.loads(_extract_json_text(text))
    except json.JSONDecodeError as exc:
        raise MemoryLLMClientError("LLM 응답이 올바른 JSON 형식이 아닙니다.") from exc

    if not isinstance(payload, dict):
        raise MemoryLLMClientError("LLM 응답 JSON은 객체 형태여야 합니다.")
    return payload


def load_prompt_text(prompt_path: str | Path) -> str:
    """프롬프트 문서에서 첫 번째 코드 블록 본문만 추출한다."""
    path = Path(prompt_path)
    content = path.read_text(encoding="utf-8")
    parts = content.split("```")
    if len(parts) < 3:
        raise MemoryLLMClientError(f"프롬프트 파일 '{path}'에 코드 블록이 없습니다.")

    prompt_body = parts[1]
    # 첫 줄의 언어 표기(text 등)를 제거하고 실제 프롬프트 본문만 남긴다.
    prompt_lines = prompt_body.splitlines()
    if not prompt_lines:
        raise MemoryLLMClientError(f"프롬프트 파일 '{path}'의 코드 블록이 비어 있습니다.")
    if prompt_lines[0].strip() in {"text", "txt", "markdown", "md"}:
        prompt_lines = prompt_lines[1:]

    prompt_text = "\n".join(prompt_lines).strip()
    if not prompt_text:
        raise MemoryLLMClientError(f"프롬프트 파일 '{path}'의 프롬프트 본문이 비어 있습니다.")
    return prompt_text


def _build_candidate_user_input(
    *,
    user_id: str,
    user_utterance: str,
    recent_context: list[str],
) -> str:
    # 후보 판정 프롬프트에 전달할 사용자 입력을 JSON 문자열로 정리한다.
    # 공급자별 클라이언트는 얇게 두고, 판단 규칙은 프롬프트에 최대한 맡긴다.
    return json.dumps(
        {
            "user_id": user_id,
            "user_utterance": user_utterance,
            "recent_context": recent_context,
        },
        ensure_ascii=False,
    )


def _build_dedup_user_input(
    *,
    user_id: str,
    memory_candidates: list[dict[str, Any]],
    existing_memories: list[dict[str, Any]],
) -> str:
    # 중복/갱신 판단 프롬프트에 전달할 비교 입력을 JSON 문자열로 정리한다.
    return json.dumps(
        {
            "user_id": user_id,
            "new_memory_candidates": memory_candidates,
            "existing_memories": existing_memories,
        },
        ensure_ascii=False,
    )


def _extract_openai_text(response_payload: dict[str, Any]) -> str:
    # OpenAI Responses API는 출력 텍스트가 여러 형태로 들어올 수 있다.
    output = response_payload.get("output", [])
    for item in output:
        for content in item.get("content", []):
            if content.get("type") == "output_text":
                return content.get("text", "")

    if "output_text" in response_payload:
        return str(response_payload["output_text"])

    raise MemoryLLMClientError("OpenAI 응답에 출력 텍스트가 없습니다.")


def _extract_claude_text(response_payload: dict[str, Any]) -> str:
    # Claude 응답 본문에서 첫 번째 텍스트 블록만 꺼낸다.
    for item in response_payload.get("content", []):
        if item.get("type") == "text":
            return item.get("text", "")

    raise MemoryLLMClientError("Claude 응답에 텍스트 콘텐츠가 없습니다.")


@dataclass(frozen=True)
class OpenAIMemoryLLMClient:
    api_key: str
    candidate_model: str
    dedup_model: str
    candidate_prompt: str
    dedup_prompt: str
    transport: HTTPJSONTransport
    base_url: str = "https://api.openai.com/v1/responses"

    async def generate_memory_candidates(
        self,
        *,
        user_id: str,
        user_utterance: str,
        recent_context: list[str],
    ) -> dict[str, Any]:
        # 후보 판정 프롬프트를 OpenAI Responses API에 보내고 JSON 결과를 돌려준다.
        response_payload = await self.transport.post_json(
            url=self.base_url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            payload={
                "model": self.candidate_model,
                "input": [
                    {"role": "system", "content": self.candidate_prompt},
                    {
                        "role": "user",
                        "content": _build_candidate_user_input(
                            user_id=user_id,
                            user_utterance=user_utterance,
                            recent_context=recent_context,
                        ),
                    },
                ],
            },
        )
        return _coerce_json_object(_extract_openai_text(response_payload))

    async def evaluate_memory_dedup(
        self,
        *,
        user_id: str,
        memory_candidates: list[dict[str, Any]],
        existing_memories: list[dict[str, Any]],
    ) -> dict[str, Any]:
        # 중복/갱신 판단 프롬프트를 OpenAI Responses API에 보내고 JSON 결과를 돌려준다.
        response_payload = await self.transport.post_json(
            url=self.base_url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            payload={
                "model": self.dedup_model,
                "input": [
                    {"role": "system", "content": self.dedup_prompt},
                    {
                        "role": "user",
                        "content": _build_dedup_user_input(
                            user_id=user_id,
                            memory_candidates=memory_candidates,
                            existing_memories=existing_memories,
                        ),
                    },
                ],
            },
        )
        return _coerce_json_object(_extract_openai_text(response_payload))


def build_openai_memory_llm_client(
    *,
    api_key: str | None = None,
    candidate_prompt_path: str | Path,
    dedup_prompt_path: str | Path,
    candidate_model: str = DEFAULT_OPENAI_CANDIDATE_MODEL,
    dedup_model: str = DEFAULT_OPENAI_DEDUP_MODEL,
    transport: HTTPJSONTransport | None = None,
) -> OpenAIMemoryLLMClient:
    """OpenAI 기반 장기기억 호출기를 바로 생성한다."""
    resolved_api_key = api_key or os.getenv("OPENAI_API_KEY")
    if not resolved_api_key:
        raise MemoryLLMClientError(
            "OpenAI 호출기를 사용하려면 OPENAI_API_KEY가 필요합니다."
        )

    return OpenAIMemoryLLMClient(
        api_key=resolved_api_key,
        candidate_model=candidate_model,
        dedup_model=dedup_model,
        candidate_prompt=load_prompt_text(candidate_prompt_path),
        dedup_prompt=load_prompt_text(dedup_prompt_path),
        transport=transport or UrllibJSONTransport(),
    )


@dataclass(frozen=True)
class ClaudeMemoryLLMClient:
    api_key: str
    candidate_model: str
    dedup_model: str
    candidate_prompt: str
    dedup_prompt: str
    transport: HTTPJSONTransport
    base_url: str = "https://api.anthropic.com/v1/messages"
    anthropic_version: str = "2023-06-01"

    async def generate_memory_candidates(
        self,
        *,
        user_id: str,
        user_utterance: str,
        recent_context: list[str],
    ) -> dict[str, Any]:
        # 후보 판정 프롬프트를 Claude Messages API에 보내고 JSON 결과를 돌려준다.
        response_payload = await self.transport.post_json(
            url=self.base_url,
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": self.anthropic_version,
                "content-type": "application/json",
            },
            payload={
                "model": self.candidate_model,
                "max_tokens": 1200,
                "system": self.candidate_prompt,
                "messages": [
                    {
                        "role": "user",
                        "content": _build_candidate_user_input(
                            user_id=user_id,
                            user_utterance=user_utterance,
                            recent_context=recent_context,
                        ),
                    }
                ],
            },
        )
        return _coerce_json_object(_extract_claude_text(response_payload))

    async def evaluate_memory_dedup(
        self,
        *,
        user_id: str,
        memory_candidates: list[dict[str, Any]],
        existing_memories: list[dict[str, Any]],
    ) -> dict[str, Any]:
        # 중복/갱신 판단 프롬프트를 Claude Messages API에 보내고 JSON 결과를 돌려준다.
        response_payload = await self.transport.post_json(
            url=self.base_url,
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": self.anthropic_version,
                "content-type": "application/json",
            },
            payload={
                "model": self.dedup_model,
                "max_tokens": 1200,
                "system": self.dedup_prompt,
                "messages": [
                    {
                        "role": "user",
                        "content": _build_dedup_user_input(
                            user_id=user_id,
                            memory_candidates=memory_candidates,
                            existing_memories=existing_memories,
                        ),
                    }
                ],
            },
        )
        return _coerce_json_object(_extract_claude_text(response_payload))


def build_claude_memory_llm_client(
    *,
    api_key: str | None = None,
    candidate_prompt_path: str | Path,
    dedup_prompt_path: str | Path,
    candidate_model: str = DEFAULT_CLAUDE_CANDIDATE_MODEL,
    dedup_model: str = DEFAULT_CLAUDE_DEDUP_MODEL,
    transport: HTTPJSONTransport | None = None,
) -> ClaudeMemoryLLMClient:
    """Claude 기반 장기기억 호출기를 바로 생성한다."""
    resolved_api_key = api_key or os.getenv("ANTHROPIC_API_KEY")
    if not resolved_api_key:
        raise MemoryLLMClientError(
            "Claude 호출기를 사용하려면 ANTHROPIC_API_KEY가 필요합니다."
        )

    return ClaudeMemoryLLMClient(
        api_key=resolved_api_key,
        candidate_model=candidate_model,
        dedup_model=dedup_model,
        candidate_prompt=load_prompt_text(candidate_prompt_path),
        dedup_prompt=load_prompt_text(dedup_prompt_path),
        transport=transport or UrllibJSONTransport(),
    )


def build_default_claude_memory_llm_client(
    *,
    api_key: str | None = None,
    candidate_model: str = DEFAULT_CLAUDE_CANDIDATE_MODEL,
    dedup_model: str = DEFAULT_CLAUDE_DEDUP_MODEL,
    transport: HTTPJSONTransport | None = None,
) -> ClaudeMemoryLLMClient:
    """기본 프롬프트 문서를 연결한 Claude 장기기억 호출기를 생성한다."""
    return build_claude_memory_llm_client(
        api_key=api_key,
        candidate_prompt_path=DEFAULT_MEMORY_CANDIDATE_PROMPT_PATH,
        dedup_prompt_path=DEFAULT_MEMORY_DEDUP_PROMPT_PATH,
        candidate_model=candidate_model,
        dedup_model=dedup_model,
        transport=transport,
    )


def build_default_openai_memory_llm_client(
    *,
    api_key: str | None = None,
    candidate_model: str = DEFAULT_OPENAI_CANDIDATE_MODEL,
    dedup_model: str = DEFAULT_OPENAI_DEDUP_MODEL,
    transport: HTTPJSONTransport | None = None,
) -> OpenAIMemoryLLMClient:
    """기본 프롬프트 문서를 연결한 OpenAI 장기기억 호출기를 생성한다."""
    return build_openai_memory_llm_client(
        api_key=api_key,
        candidate_prompt_path=DEFAULT_MEMORY_CANDIDATE_PROMPT_PATH,
        dedup_prompt_path=DEFAULT_MEMORY_DEDUP_PROMPT_PATH,
        candidate_model=candidate_model,
        dedup_model=dedup_model,
        transport=transport,
    )
