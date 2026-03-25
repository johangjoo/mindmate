from __future__ import annotations

import asyncio

from audio.sounddevice_io import SoundDeviceAudioIO
from config import load_config
from console_session import run_console_session
from realtime_client import RealtimeClient, RealtimeClientOptions
from wakeword.porcupine_detector import PorcupineWakeWordDetector


async def _main() -> None:
    config = load_config()
    barge_in_enabled = config.profile.aec_enabled and config.profile.barge_in_enabled
    print(f"[프로필] {config.profile_name} ({config.profile_path})")
    wake_detector = PorcupineWakeWordDetector(
        access_key=config.picovoice_access_key,
        wake_phrases=config.profile.wake_phrases,
        builtin_keywords=config.profile.wake_builtin_keywords,
        keyword_paths=config.profile.wake_keyword_paths,
        model_path=config.profile.wake_model_path,
        sensitivity=config.profile.wake_sensitivity,
        debounce_seconds=config.profile.wake_debounce_seconds,
        input_device=config.profile.input_device,
    )

    print(f"[대기 모드] 호출어를 기다리는 중: {', '.join(config.profile.wake_phrases)}")

    while True:
        detected_phrase = await wake_detector.wait_for_wake_phrase()
        print(f"[웨이크워드 감지] {detected_phrase}")

        client = RealtimeClient(
            RealtimeClientOptions(
                api_key=config.api_key,
                model=config.model,
                voice=config.profile.voice,
                instructions=config.profile.instructions,
                language=config.profile.language,
                transcription_prompt=config.profile.transcription_prompt,
                barge_in_enabled=barge_in_enabled,
            )
        )
        audio_io = SoundDeviceAudioIO(
            sample_rate=config.profile.sample_rate,
            chunk_ms=config.profile.chunk_ms,
            input_device=config.profile.input_device,
            output_device=config.profile.output_device,
        )

        reason = await run_console_session(
            client,
            audio_io,
            idle_timeout_seconds=config.profile.awake_idle_seconds,
            barge_in_enabled=barge_in_enabled,
        )

        if reason == "exit":
            break

        print(f"[대기 모드] 호출어를 기다리는 중: {', '.join(config.profile.wake_phrases)}")


if __name__ == "__main__":
    asyncio.run(_main())
