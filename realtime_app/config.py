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
DEFAULT_USER_ID: str = "저향쯔"

# 메모리 백엔드를 어떤 저장소로 볼지 정한다.
# - sqlite: 기존 realtime_app/db/db_helper.py
# - remote_api: 외부 메모리 API 서버를 HTTP로 호출
REALTIME_MEMORY_BACKEND: str = (
    os.getenv("REALTIME_MEMORY_BACKEND", "remote_api").strip().lower() or "remote_api"
)

# 외부 메모리 API 기본 주소다.
MEMORY_API_BASE_URL: str = (
    os.getenv("MEMORY_API_BASE_URL", "http://127.0.0.1:8000").strip().rstrip("/")
)

# 툴 호출이 오래 멈추지 않도록 HTTP 타임아웃을 분리한다.
MEMORY_API_TIMEOUT_SECONDS: int = int(
    os.getenv("MEMORY_API_TIMEOUT_SECONDS", "10")
)

# 사용자의 발화가 확정되면 메모리 저장 도구를 자동으로 호출할지 정한다.
# - true: 텍스트 입력, 음성 전사 완료 시점마다 자동 저장
# - false: 모델이 tool call을 했을 때만 저장
AUTO_SAVE_USER_UTTERANCES: bool = (
    os.getenv("AUTO_SAVE_USER_UTTERANCES", "true").strip().lower()
    not in {"0", "false", "no", "off"}
)
