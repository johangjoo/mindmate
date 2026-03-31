"""realtime_app 전체에서 공통으로 사용하는 설정값 모음."""

from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*args, **kwargs) -> bool:
        return False


def _resolve_env_path() -> Path:
    """사용할 .env 파일 경로를 고른다.

    우선 realtime_app 폴더 안의 .env를 찾고,
    없으면 프로젝트 루트의 .env를 사용한다.
    """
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

DATABASE_PATH: str = os.getenv(
    "MINDMATE_DB_PATH",
    str((Path(__file__).resolve().parent / "data" / "mindmate.db").resolve()),
)

REDIS_HOST: str = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT: int = int(os.getenv("REDIS_PORT", "6379"))
MONGO_URI: str = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB_NAME: str = "mindmate"

STM_MAX_PAIRS: int = 10
STM_TTL: int = 3600

ROBOT_NAME: str = "MindMate"
DEFAULT_USER_ID: str = "user_001"
