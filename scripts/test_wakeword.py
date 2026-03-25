from __future__ import annotations

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import load_config
from src.wakeword.porcupine_detector import PorcupineWakeWordDetector


async def main() -> None:
    config = load_config()
    profile = config.profile

    print(f"프로필: {config.profile_name} ({config.profile_path})")
    print("Porcupine 웨이크워드 디버그 모드입니다.")
    print(f"호출어 후보: {', '.join(profile.wake_phrases)}")
    if profile.wake_builtin_keywords:
        print(f"내장 키워드: {', '.join(profile.wake_builtin_keywords)}")
    if profile.wake_keyword_paths:
        print(f"키워드 파일: {', '.join(str(path) for path in profile.wake_keyword_paths)}")
    if profile.wake_model_path is not None:
        print(f"언어 모델: {profile.wake_model_path}")
    print("마이크에 대고 호출어를 말해보세요. 종료는 Ctrl+C 입니다.")

    detector = PorcupineWakeWordDetector(
        access_key=config.picovoice_access_key,
        wake_phrases=profile.wake_phrases,
        builtin_keywords=profile.wake_builtin_keywords,
        keyword_paths=profile.wake_keyword_paths,
        model_path=profile.wake_model_path,
        sensitivity=profile.wake_sensitivity,
        debounce_seconds=profile.wake_debounce_seconds,
        input_device=profile.input_device,
        on_recognition=print_recognition,
    )

    while True:
        phrase = await detector.wait_for_wake_phrase()
        print(f"[감지 성공] {phrase}")


def print_recognition(kind: str, text: str) -> None:
    print(f"[{kind}] {text}")


if __name__ == "__main__":
    asyncio.run(main())
