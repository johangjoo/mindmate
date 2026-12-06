"""카메라·음성·네트워크를 열지 않고 선택한 역할의 로컬 실행 준비를 점검한다."""
import argparse
from importlib import import_module
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import config


BUNDLE = Path(__file__).resolve().parent
PACKAGES = {
    'device': ('numpy', 'cv2', 'dotenv', 'sounddevice', 'websocket', 'tzdata'),
    'gui': ('numpy', 'cv2', 'dotenv', 'tkinter'),
    'web': ('numpy', 'cv2', 'dotenv', 'PIL.Image', 'torch', 'torchvision', 'transformers', 'accelerate', 'bitsandbytes'),
}
FILES = {
    'web': ('proactive_v3/site/index.html', 'proactive_v3/site/ui.js',
            'proactive_v3/site/camera.js', 'proactive_v3/site/style.css',
            'experiments/activity_recognition/assets/camera_blocked_signature.json'),
    'device': ('proactive_v1/settings.json', 'proactive_v1/laptop_settings.json',
               'proactive_v1/model_manifest.json', 'proactive_v2/operations_settings.json',
               'proactive_v2/visual_intent_settings.json'),
}


def valid_url(value: str, *, base_only: bool) -> bool:
    try:
        parts = urlsplit(value)
        return bool(parts.scheme in ('https', 'http') and parts.hostname and parts.port != 0
                    and parts.username is None and parts.password is None and not parts.query
                    and not parts.fragment and not any(c.isspace() for c in value)
                    and (not base_only or parts.path in ('', '/')))
    except ValueError:
        return False


def model_files_present() -> bool:
    from proactive_v2.qwen_backend import model_directory

    try:
        root = model_directory()
        required = ('config.json', 'tokenizer_config.json', 'tokenizer.json', 'preprocessor_config.json',
                    'chat_template.json', 'model.safetensors.index.json')
        if not all((root / name).is_file() for name in required):
            return False
        index = json.loads((root / 'model.safetensors.index.json').read_text(encoding='utf-8'))
        shards = set(index['weight_map'].values())
        return bool(shards) and all((root / name).is_file() for name in shards)
    except (KeyError, AttributeError, OSError, TypeError, ValueError):
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('role', choices=('device', 'server', 'web', 'gui'))
    role = parser.parse_args().role
    checks = {}
    deps = PACKAGES['web' if role == 'server' else role]
    for package in deps:
        try:
            import_module(package)
        except (ImportError, OSError, RuntimeError):
            checks[package] = False
        else:
            checks[package] = True

    for name in ('prompt.txt', *FILES.get(role, ())):
        path = BUNDLE / name
        try:
            if path.suffix == '.json':
                json.loads(path.read_text(encoding='utf-8'))
            checks[name] = path.is_file() and path.stat().st_size > 0
        except (OSError, ValueError):
            checks[name] = False

    if role in ('server', 'web'):
        checks['CUDA'] = checks['torch'] and import_module('torch').cuda.is_available()
        checks['MINDMATE_VLM_MODEL_PATH (Qwen checkpoint)'] = model_files_present()
    if role in ('server', 'gui', 'device'):
        token = os.getenv('MINDMATE_VLM_SERVER_TOKEN', '')
        checks['MINDMATE_VLM_SERVER_TOKEN'] = len(token) >= 24 and not any(c.isspace() for c in token)
    if role in ('gui', 'device'):
        checks['MINDMATE_VLM_SERVER_URL'] = valid_url(os.getenv('MINDMATE_VLM_SERVER_URL', ''), base_only=True)
    if role == 'device':
        checks['MINDMATE_SERVER_URL'] = valid_url(config.MEMORY_API_BASE_URL, base_only=False)
        checks['MINDMATE_USER_ID'] = bool(config.DEFAULT_USER_ID)
        checks['MINDMATE_API_KEY'] = bool(config.MEMORY_API_KEY)
        checks['OPENAI_API_KEY'] = bool(config.API_KEY)

    for name, ready in checks.items():
        print(f"[{'OK' if ready else 'MISSING/INVALID'}] {name}")
    return 0 if all(checks.values()) else 1
