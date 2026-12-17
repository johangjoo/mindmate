"""Validated GPT-5.4 mini storage adapter; no database or evaluation dependencies."""
from __future__ import annotations

import json
import logging
import os
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from server.future_tasks import ExtractedTask

PROMPT_VERSION = "mini-v4-production-20261207-multilingual"
PROMPTS = Path(__file__).parent / "prompts"
logger = logging.getLogger(__name__)


def is_mini(model: str) -> bool:
    return model == "gpt-5.4-mini" or model.startswith("gpt-5.4-mini-")


def settings() -> dict:
    effort = os.getenv("MINDMATE_MEMORY_REASONING_EFFORT", "medium")
    limit = int(os.getenv("MINDMATE_MEMORY_MAX_OUTPUT_TOKENS", "100000"))
    if effort not in {"none", "low", "medium", "high", "xhigh"}:
        raise ValueError("Invalid memory reasoning effort")
    if not 1 <= limit <= 128000:
        raise ValueError("Memory output limit must be between 1 and 128000")
    return dict(reasoning_effort=effort, max_completion_tokens=limit)


def request_json(client, model: str, messages: list[dict], operation: str) -> dict:
    # A failed update must not be silently interpreted as a new fact.
    response = client.with_options(timeout=180.0, max_retries=0).chat.completions.create(
        model=model, messages=messages, response_format={"type": "json_object"},
        **settings(),
    )
    usage = response.usage
    logger.info("memory_writer operation=%s model=%s prompt=%s input=%s output=%s",
                operation, response.model, PROMPT_VERSION,
                getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None))
    if not response.choices:
        raise ValueError("Memory writer returned no choices")
    choice = response.choices[0]
    if choice.finish_reason != "stop" or getattr(choice.message, "refusal", None):
        raise ValueError("Memory writer did not finish successfully")
    try:
        data = json.loads(choice.message.content or "")
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Memory writer returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise ValueError("Memory writer must return a JSON object")
    return data


class MemoryFact(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)
    content: str = Field(min_length=1)
    summary_for_prompt: str = Field(min_length=1)
    memory_type: Literal["preference", "event", "task", "identity", "relationship", "routine",
                         "concern", "knowledge", "learning_progress", "asked_topic", "current_state",
                         "weak_point", "review_needed", "learning_preference", "session_progress",
                         "recipe", "recent_meal", "recent_cooking_event"]
    scope: Literal["shared", "character_private", "blocked"]
    # Accept historical owners for old adapters, but never create a new partition.
    owner_character_id: str | None
    domain_tags: list[str]
    importance: int = Field(ge=1, le=5, strict=True)
    event_time: date | None
    valid_until: date | None
    confidence: float = Field(ge=0, le=1)
    sensitivity: Literal["low", "normal", "sensitive"]
    conflict_group_id: str | None
    validity_status: Literal["current", "outdated", "uncertain"]
    source_turn_ids: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def owner_matches_scope(self):
        if self.scope == "character_private" and self.owner_character_id is None:
            raise ValueError("Private fact requires owner")
        if self.scope == "shared" and self.owner_character_id is not None:
            raise ValueError("Shared fact cannot have private owner")
        if self.scope == "character_private":
            self.scope = "shared"
        self.owner_character_id = None
        return self


def extract(client, model: str, turns: list[dict], session_date: date | None,
            character: str | None) -> tuple[list[dict], list[dict]]:
    dialogue = [dict(turn_id=f"t{i}", index=i, role=t.get("role"), text=t.get("text"),
                     session_date=session_date.isoformat() if session_date else None)
                for i, t in enumerate(turns)]
    sources = {t["turn_id"]: t for t in dialogue if t["role"] == "user"}
    if not sources:
        return [], []
    data = request_json(client, model, [
        dict(role="system", content=(PROMPTS / "mini_extraction_v4.txt").read_text(encoding="utf-8")),
        dict(role="user", content=json.dumps(dict(
            as_of_date=session_date.isoformat() if session_date else None,
            memory_scope="user_shared", source_character=character,
            dialogue=dialogue), ensure_ascii=False)),
    ], "extraction")
    return validate_extraction(data, sources)


def validate_extraction(data: dict, sources: dict) -> tuple[list[dict], list[dict]]:
    if not all(isinstance(data.get(k), list) for k in ("facts", "future_tasks")):
        raise ValueError("Extraction requires facts and future_tasks arrays")
    result = {"facts": [], "future_tasks": []}
    # Validate the entire response before store_facts can mutate any existing memory.
    for kind in result:
        for item in data[kind]:
            if not isinstance(item, dict):
                raise ValueError("Memory item must be an object")
            ids = item.get("source_turn_ids")
            if not isinstance(ids, list) or not ids or any(
                    not isinstance(i, str) or i not in sources for i in ids):
                raise ValueError("Memory item requires actual user sources")
            if kind == "facts":
                parsed = MemoryFact.model_validate(item).model_dump(mode="json")
            else:
                source = max((sources[i] for i in ids), key=lambda t: t["index"])
                if (not isinstance(item.get("source_quote"), str) or
                        not item["source_quote"].strip() or item["source_quote"] not in source["text"]):
                    raise ValueError("Task quote is not in cited user speech")
                parsed = ExtractedTask.model_validate(
                    item | {"source_turn_index": source["index"]}).model_dump(mode="json")
            result[kind].append(parsed)
    return result["facts"], result["future_tasks"]


def decide(client, model: str, new_fact: dict, candidates: list[dict]) -> dict:
    block = "\n".join(
        f"- id={c['memory_id']} (type={c.get('memory_type') or '-'}, "
        f"event={c.get('event_time') or '-'}, sim={c.get('sim', 0):.2f}): {c['content']}"
        for c in candidates)
    prompt = (PROMPTS / "mini_reconciliation.txt").read_text(encoding="utf-8").format(
        new_content=new_fact.get("content", ""), new_type=new_fact.get("memory_type") or "-",
        new_event_time=new_fact.get("event_time") or "-", candidates_block=block)
    data = request_json(client, model, [dict(role="user", content=prompt)], "reconciliation")
    action = data.get("action")
    if action not in {"ADD", "UPDATE", "NOOP", "CONFLICT"}:
        raise ValueError("Invalid memory update action")
    if action != "ADD" and (type(data.get("target_id")) is not int or
                            data["target_id"] not in {c["memory_id"] for c in candidates}):
        raise ValueError("Memory update target is outside supplied candidates")
    return data
