"""V3.5 폴더의 .env와 실행 환경에서 기기 및 서버 설정을 읽는다."""
import os
from pathlib import Path


def _load_environment(path: Path) -> None:
    if not path.is_file():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        for row in path.read_text(encoding='utf-8-sig').splitlines():
            line = row.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            if key.strip():
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    else:
        load_dotenv(path, encoding='utf-8-sig', override=False)


def _env_value(*names: str, default: str = '') -> str:
    for name in names:
        value = os.getenv(name, '').strip()
        if value:
            return value
    return default


_load_environment(Path(__file__).resolve().with_name('.env'))

API_KEY = _env_value('OPENAI_API_KEY')
MODEL = _env_value('OPENAI_REALTIME_MODEL', default='gpt-realtime-mini')
WS_URL = f'wss://api.openai.com/v1/realtime?model={MODEL}'
REALTIME_HEADERS = [f'Authorization: Bearer {API_KEY}']

DEFAULT_USER_ID = _env_value('MINDMATE_USER_ID', 'DEFAULT_USER_ID')
MEMORY_API_BASE_URL = _env_value('MINDMATE_SERVER_URL', 'MEMORY_API_BASE_URL').rstrip('/')
MEMORY_API_KEY = _env_value('MINDMATE_API_KEY', 'MEMORY_API_KEY')
