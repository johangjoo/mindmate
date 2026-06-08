from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SETTINGS_DIR = PROJECT_ROOT / "settings"
DEFAULT_ASSISTANT_PROFILE_PATH = SETTINGS_DIR / "assistant_profile.json"


@dataclass(slots=True, frozen=True)
class AssistantProfile:
    name: str
    voice: str
    language: str
    sample_rate: int
    chunk_ms: int
    aec_enabled: bool
    barge_in_enabled: bool
    vad_threshold: float
    vad_prefix_padding_ms: int
    vad_silence_duration_ms: int
    input_device: str
    output_device: str
    wake_engine: str
    wake_phrases: tuple[str, ...]
    wake_aliases: tuple[str, ...]
    wake_builtin_keywords: tuple[str, ...]
    wake_keyword_paths: tuple[Path, ...]
    wake_model_path: Path | None
    wake_sensitivity: float
    wake_debounce_seconds: float
    awake_idle_seconds: int
    transcription_prompt: str
    instructions: str


@dataclass(slots=True, frozen=True)
class AppConfig:
    api_key: str
    model: str
    reasoning_effort: str
    transcribe_model: str
    picovoice_access_key: str
    memory_server_url: str
    memory_user_id: str
    memory_api_key: str
    memory_character_id: str
    profile_name: str
    profile_path: Path
    profile: AssistantProfile


def load_config() -> AppConfig:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is required. Copy .env.example to .env and fill it in.")

    profile_name, profile_path = resolve_assistant_profile_path()
    profile = load_assistant_profile(profile_path)

    picovoice_access_key = os.getenv("PICOVOICE_ACCESS_KEY", "").strip()
    if profile.wake_engine == "porcupine" and not picovoice_access_key:
        raise RuntimeError(
            "PICOVOICE_ACCESS_KEY is required when the selected profile uses the porcupine wake engine."
        )

    return AppConfig(
        api_key=api_key,
        model=os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime-2").strip(),
        reasoning_effort=os.getenv("OPENAI_REALTIME_REASONING_EFFORT", "low").strip(),
        transcribe_model=os.getenv("OPENAI_TRANSCRIBE_MODEL", "gpt-4o-mini-transcribe").strip(),
        picovoice_access_key=picovoice_access_key,
        memory_server_url=os.getenv("MINDMATE_SERVER_URL", "").strip().rstrip("/"),
        memory_user_id=os.getenv("MINDMATE_USER_ID", "").strip(),
        memory_api_key=os.getenv("MINDMATE_API_KEY", "").strip(),
        memory_character_id=os.getenv("MINDMATE_CHARACTER_ID", "study").strip() or "study",
        profile_name=profile_name,
        profile_path=profile_path,
        profile=profile,
    )


def resolve_assistant_profile_path() -> tuple[str, Path]:
    profile_name = os.getenv("MINDMATE_PROFILE", "pc").strip().lower()
    if not profile_name:
        return "default", DEFAULT_ASSISTANT_PROFILE_PATH

    candidate = SETTINGS_DIR / f"assistant_profile.{profile_name}.json"
    if not candidate.exists():
        raise RuntimeError(f"No assistant profile matched MINDMATE_PROFILE={profile_name!r}: {candidate}")
    return profile_name, candidate


def load_assistant_profile(profile_path: Path) -> AssistantProfile:
    if not profile_path.exists():
        raise RuntimeError(f"Assistant profile file was not found: {profile_path}")

    raw = profile_path.read_text(encoding="utf-8")
    data = json.loads(raw)

    wake_engine = read_optional_string(data, "wake_engine", default="sherpa").lower()
    wake_keyword_paths = tuple(
        PROJECT_ROOT / item for item in read_optional_string_list(data, "wake_keyword_paths")
    )
    wake_model_path = read_optional_string(data, "wake_model_path", default="")

    return AssistantProfile(
        name=read_required_string(data, "name"),
        voice=read_required_string(data, "voice"),
        language=read_required_string(data, "language"),
        sample_rate=read_required_int(data, "sample_rate"),
        chunk_ms=read_required_int(data, "chunk_ms"),
        aec_enabled=read_optional_bool(data, "aec_enabled", default=False),
        barge_in_enabled=read_optional_bool(data, "barge_in_enabled", default=False),
        vad_threshold=read_vad_threshold(data),
        vad_prefix_padding_ms=read_optional_int(data, "vad_prefix_padding_ms", default=300),
        vad_silence_duration_ms=read_optional_int(data, "vad_silence_duration_ms", default=350),
        input_device=read_required_string(data, "input_device"),
        output_device=read_required_string(data, "output_device"),
        wake_engine=wake_engine,
        wake_phrases=tuple(read_required_string_list(data, "wake_phrases")),
        wake_aliases=tuple(read_required_string_list(data, "wake_aliases")),
        wake_builtin_keywords=tuple(read_optional_string_list(data, "wake_builtin_keywords")),
        wake_keyword_paths=wake_keyword_paths,
        wake_model_path=(PROJECT_ROOT / wake_model_path) if wake_model_path else None,
        wake_sensitivity=read_required_float(data, "wake_sensitivity"),
        wake_debounce_seconds=read_required_float(data, "wake_debounce_seconds"),
        awake_idle_seconds=read_required_int(data, "awake_idle_seconds"),
        transcription_prompt=read_optional_string(data, "transcription_prompt", default=""),
        instructions=read_required_string(data, "instructions"),
    )


def read_required_string(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"assistant_profile.json field {key!r} must be a non-empty string.")
    return value.strip()


def read_required_int(data: dict[str, Any], key: str) -> int:
    value = data.get(key)
    if not isinstance(value, int):
        raise RuntimeError(f"assistant_profile.json field {key!r} must be an integer.")
    return value


def read_required_float(data: dict[str, Any], key: str) -> float:
    value = data.get(key)
    if not isinstance(value, (int, float)):
        raise RuntimeError(f"assistant_profile.json field {key!r} must be numeric.")
    return float(value)


def read_optional_int(data: dict[str, Any], key: str, default: int) -> int:
    value = data.get(key, default)
    if not isinstance(value, int):
        raise RuntimeError(f"assistant_profile.json field {key!r} must be an integer.")
    return value


def read_optional_float(data: dict[str, Any], key: str, default: float) -> float:
    value = data.get(key, default)
    if not isinstance(value, (int, float)):
        raise RuntimeError(f"assistant_profile.json field {key!r} must be numeric.")
    return float(value)


def read_vad_threshold(data: dict[str, Any]) -> float:
    threshold = read_optional_float(data, "vad_threshold", default=0.5)
    if not 0.0 <= threshold <= 1.0:
        raise RuntimeError("assistant_profile.json field 'vad_threshold' must be between 0.0 and 1.0.")
    return threshold


def read_required_string_list(data: dict[str, Any], key: str) -> list[str]:
    value = data.get(key)
    if not isinstance(value, list) or not value:
        raise RuntimeError(f"assistant_profile.json field {key!r} must be a non-empty list.")

    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise RuntimeError(f"assistant_profile.json field {key!r} contains an empty item.")
        result.append(item.strip())
    return result


def read_optional_string_list(data: dict[str, Any], key: str) -> list[str]:
    value = data.get(key, [])
    if value is None:
        return []
    if not isinstance(value, list):
        raise RuntimeError(f"assistant_profile.json field {key!r} must be a list.")

    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise RuntimeError(f"assistant_profile.json field {key!r} contains an empty item.")
        result.append(item.strip())
    return result


def read_optional_bool(data: dict[str, Any], key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise RuntimeError(f"assistant_profile.json field {key!r} must be a bool.")
    return value


def read_optional_string(data: dict[str, Any], key: str, default: str) -> str:
    value = data.get(key, default)
    if not isinstance(value, str):
        raise RuntimeError(f"assistant_profile.json field {key!r} must be a string.")
    return value.strip()
