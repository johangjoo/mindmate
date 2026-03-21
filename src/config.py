from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSISTANT_PROFILE_PATH = PROJECT_ROOT / "settings" / "assistant_profile.json"


@dataclass(slots=True, frozen=True)
class AssistantProfile:
    name: str
    voice: str
    language: str
    sample_rate: int
    chunk_ms: int
    aec_enabled: bool
    barge_in_enabled: bool
    input_device: str
    output_device: str
    wake_phrases: tuple[str, ...]
    wake_aliases: tuple[str, ...]
    wake_model_paths: tuple[Path, ...]
    wake_sample_rate: int
    wake_threshold: float
    wake_patience: int
    wake_debounce_seconds: float
    wake_vad_threshold: float
    wake_inference_framework: str
    awake_idle_seconds: int
    transcription_prompt: str
    instructions: str


@dataclass(slots=True, frozen=True)
class AppConfig:
    api_key: str
    model: str
    profile: AssistantProfile


def load_config() -> AppConfig:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENAI_API_KEY가 필요합니다. .env.example을 .env로 복사한 뒤 값을 넣어주세요."
        )

    profile = load_assistant_profile()

    return AppConfig(
        api_key=api_key,
        model=os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime"),
        profile=profile,
    )


def load_assistant_profile() -> AssistantProfile:
    if not ASSISTANT_PROFILE_PATH.exists():
        raise RuntimeError(
            f"초기설정 파일이 없습니다: {ASSISTANT_PROFILE_PATH}. "
            "settings/assistant_profile.json 파일을 확인해주세요."
        )

    raw = ASSISTANT_PROFILE_PATH.read_text(encoding="utf-8")
    data = json.loads(raw)
    wake_model_paths = tuple(
        PROJECT_ROOT / item for item in read_required_string_list(data, "wake_model_paths")
    )

    return AssistantProfile(
        name=read_required_string(data, "name"),
        voice=read_required_string(data, "voice"),
        language=read_required_string(data, "language"),
        sample_rate=read_required_int(data, "sample_rate"),
        chunk_ms=read_required_int(data, "chunk_ms"),
        aec_enabled=read_optional_bool(data, "aec_enabled", default=False),
        barge_in_enabled=read_optional_bool(data, "barge_in_enabled", default=False),
        input_device=read_required_string(data, "input_device"),
        output_device=read_required_string(data, "output_device"),
        wake_phrases=tuple(read_required_string_list(data, "wake_phrases")),
        wake_aliases=tuple(read_required_string_list(data, "wake_aliases")),
        wake_model_paths=wake_model_paths,
        wake_sample_rate=read_required_int(data, "wake_sample_rate"),
        wake_threshold=read_required_float(data, "wake_threshold"),
        wake_patience=read_required_int(data, "wake_patience"),
        wake_debounce_seconds=read_required_float(data, "wake_debounce_seconds"),
        wake_vad_threshold=read_required_float(data, "wake_vad_threshold"),
        wake_inference_framework=read_required_string(data, "wake_inference_framework"),
        awake_idle_seconds=read_required_int(data, "awake_idle_seconds"),
        transcription_prompt=read_optional_string(data, "transcription_prompt", default=""),
        instructions=read_required_string(data, "instructions"),
    )


def read_required_string(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"assistant_profile.json의 '{key}' 값이 비어 있거나 문자열이 아닙니다.")
    return value.strip()


def read_required_int(data: dict[str, Any], key: str) -> int:
    value = data.get(key)
    if not isinstance(value, int):
        raise RuntimeError(f"assistant_profile.json의 '{key}' 값이 정수가 아닙니다.")
    return value


def read_required_float(data: dict[str, Any], key: str) -> float:
    value = data.get(key)
    if not isinstance(value, (int, float)):
        raise RuntimeError(f"assistant_profile.json의 '{key}' 값이 숫자가 아닙니다.")
    return float(value)


def read_required_string_list(data: dict[str, Any], key: str) -> list[str]:
    value = data.get(key)
    if not isinstance(value, list) or not value:
        raise RuntimeError(f"assistant_profile.json의 '{key}' 값이 비어 있거나 배열이 아닙니다.")

    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise RuntimeError(f"assistant_profile.json의 '{key}' 항목에 빈 문자열이 있습니다.")
        result.append(item.strip())
    return result


def read_optional_bool(data: dict[str, Any], key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise RuntimeError(f"assistant_profile.json의 '{key}' 값이 bool이 아닙니다.")
    return value


def read_optional_string(data: dict[str, Any], key: str, default: str) -> str:
    value = data.get(key, default)
    if not isinstance(value, str):
        raise RuntimeError(f"assistant_profile.json의 '{key}' 값이 문자열이 아닙니다.")
    return value.strip()
