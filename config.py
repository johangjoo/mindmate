"""프로젝트 전역에서 함께 사용하는 설정 모음."""

from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*args, **kwargs) -> bool:
        return False


def _resolve_env_path() -> Path:
    """현재 프로젝트 구조에서 가장 가까운 .env 파일 경로를 찾는다."""

    base_dir = Path(__file__).resolve().parent
    candidates = [
        base_dir / ".env",
        base_dir.parent / ".env",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[-1]


_ENV_PATH = _resolve_env_path()
load_dotenv(_ENV_PATH)

API_KEY: str = os.getenv("OPENAI_API_KEY", "").strip()
MODEL: str = os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime-mini").strip() or "gpt-realtime-mini"

WS_URL: str = f"wss://api.openai.com/v1/realtime?model={MODEL}"
AUTH_HEADER: str = f"Authorization: Bearer {API_KEY}"
BETA_HEADER: str = "OpenAI-Beta: realtime=v1"

SAMPLE_RATE: int = 24_000
CHANNELS: int = 1
AUDIO_FORMAT: str = "pcm16"
VOICE: str = os.getenv("OPENAI_VOICE", "alloy").strip() or "alloy"
DEFAULT_WEATHER_LOCATION: str = (
    os.getenv("DEFAULT_WEATHER_LOCATION", "Seoul").strip() or "Seoul"
)

RECONNECT_MAX_RETRIES: int = 3
RECONNECT_DELAY_SEC: float = 2.0

ROBOT_NAME: str = os.getenv("ROBOT_NAME", "MindMate").strip() or "MindMate"
DEFAULT_USER_ID: str = (
    os.getenv("DEFAULT_USER_ID", "user_005").strip() or "user_005"
)

# MindMate는 원격 메모리 API와 통신한다.
MEMORY_API_BASE_URL: str = (
    os.getenv("MEMORY_API_BASE_URL", "http://127.0.0.1:8000").strip().rstrip("/")
)

MEMORY_API_TIMEOUT_SECONDS: int = int(
    os.getenv("MEMORY_API_TIMEOUT_SECONDS", "10")
)

AUTO_SAVE_USER_UTTERANCES: bool = (
    os.getenv("AUTO_SAVE_USER_UTTERANCES", "true").strip().lower()
    not in {"0", "false", "no", "off"}
)
