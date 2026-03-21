from __future__ import annotations

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import load_config
from src.wakeword.vosk_detector import VoskWakeWordDetector


async def main() -> None:
    config = load_config()
    profile = config.profile

    print("웨이크워드 디버그 모드입니다.")
    print(f"호출어 후보: {', '.join(profile.wake_aliases)}")
    print(f"모델 경로: {profile.wake_model_path}")
    print("마이크에 대고 호출어를 말해보세요. 종료는 Ctrl+C 입니다.")

    detector = VoskWakeWordDetector(
        model_path=profile.wake_model_path,
        wake_phrases=profile.wake_aliases,
        sample_rate=profile.wake_sample_rate,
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
