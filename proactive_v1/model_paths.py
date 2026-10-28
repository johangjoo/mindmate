"""가중치를 이동하지 않고 기존 4B 모델의 로컬 위치만 선택한다."""
import os
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def qwen4b_model_path(default: str | Path) -> str:
    """빈 설정은 기존 기본값, 명시된 경로는 저장소 기준의 실제 디렉터리다."""
    value=os.getenv('MINDMATE_VLM_MODEL_PATH','').strip()
    if not value:return str(default)
    path=Path(value).expanduser()
    if not path.is_absolute():path=ROOT/path
    path=path.resolve()
    if not path.is_dir():raise FileNotFoundError('MINDMATE_VLM_MODEL_PATH directory not found')
    return str(path)
