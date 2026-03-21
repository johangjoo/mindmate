from __future__ import annotations

import asyncio

from audio.sounddevice_io import SoundDeviceAudioIO
from config import load_config
from console_session import run_console_session
from realtime_client import RealtimeClient, RealtimeClientOptions


# 프로그램 시작점입니다.
# 설정을 읽고 Realtime 클라이언트와 오디오 입출력 계층을 만든 뒤,
# 실제 실행 루프를 console_session으로 넘깁니다.
async def _main() -> None:
    config = load_config()
    client = RealtimeClient(
        RealtimeClientOptions(
            api_key=config.api_key,
            model=config.model,
            voice=config.profile.voice,
            instructions=config.profile.instructions,
            language=config.profile.language,
            transcription_prompt=config.profile.transcription_prompt,
        )
    )
    audio_io = SoundDeviceAudioIO(
        sample_rate=config.profile.sample_rate,
        chunk_ms=config.profile.chunk_ms,
    )
    await run_console_session(client, audio_io)


if __name__ == "__main__":
    asyncio.run(_main())
