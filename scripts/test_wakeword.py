from __future__ import annotations

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import load_config
from src.wakeword.openwakeword_detector import OpenWakeWordDetector


async def main() -> None:
    config = load_config()
    profile = config.profile

    print("웨이크워드 디버그 모드입니다.")
    print(f"호출어 후보: {', '.join(profile.wake_aliases)}")
    print(f"모델 경로: {', '.join(str(path) for path in profile.wake_model_paths)}")
    print("마이크에 대고 호출어를 말해보세요. 종료는 Ctrl+C 입니다.")

    detector = OpenWakeWordDetector(
        model_paths=profile.wake_model_paths,
        wake_phrases=profile.wake_aliases,
        sample_rate=profile.wake_sample_rate,
        threshold=profile.wake_threshold,
        patience=profile.wake_patience,
        debounce_seconds=profile.wake_debounce_seconds,
        vad_threshold=profile.wake_vad_threshold,
        inference_framework=profile.wake_inference_framework,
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
