from __future__ import annotations

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import load_config
from src.wakeword.factory import create_wakeword_detector


async def main() -> None:
    config = load_config()
    profile = config.profile

    print(f"[profile] {config.profile_name} ({config.profile_path})")
    print(f"[engine] {profile.wake_engine}")
    print(f"[phrases] {', '.join(profile.wake_phrases)}")
    if profile.wake_engine == "porcupine" and profile.wake_builtin_keywords:
        print(f"[builtin keywords] {', '.join(profile.wake_builtin_keywords)}")
    if profile.wake_engine == "porcupine" and profile.wake_keyword_paths:
        print(f"[keyword paths] {', '.join(str(path) for path in profile.wake_keyword_paths)}")
    if profile.wake_engine == "porcupine" and profile.wake_model_path is not None:
        print(f"[model] {profile.wake_model_path}")
    if profile.wake_engine == "openwakeword":
        print(
            "[model] "
            + ", ".join(str(path) for path in profile.wake_openwakeword_model_paths)
        )
    print("Speak the wake phrase into the microphone. Press Ctrl+C to stop.")

    detector = create_wakeword_detector(config, on_recognition=print_recognition)

    while True:
        phrase = await detector.wait_for_wake_phrase()
        print(f"[detected] {phrase}")


def print_recognition(kind: str, text: str) -> None:
    print(f"[{kind}] {text}")


if __name__ == "__main__":
    asyncio.run(main())
