from __future__ import annotations

import asyncio

from audio.sounddevice_io import SoundDeviceAudioIO
from config import load_config
from console_session import run_console_session
from memory_server_client import MemoryServerClient
from realtime_client import RealtimeClient, RealtimeClientOptions
from session_prompt import build_instructions
from tools import TOOL_DEFINITIONS, set_default_location, set_memory_server_config
from wakeword.factory import create_wakeword_detector


async def _main() -> None:
    config = load_config()
    barge_in_enabled = config.profile.aec_enabled and config.profile.barge_in_enabled
    current_character_id = config.memory_character_id
    pending_text: str | None = None
    memory_server_client = MemoryServerClient(
        base_url=config.memory_server_url,
        user_id=config.memory_user_id,
        api_key=config.memory_api_key,
        character_id=current_character_id,
    )
    set_memory_server_config(
        base_url=config.memory_server_url,
        user_id=config.memory_user_id,
        api_key=config.memory_api_key,
        character_id=current_character_id,
    )
    print(f"[profile] {config.profile_name} ({config.profile_path})")
    if memory_server_client.enabled:
        print(
            f"[memory] connecting -> {config.memory_server_url} "
            f"(user_id={config.memory_user_id}, character={current_character_id})"
        )
        if await memory_server_client.verify():
            print("[memory] user verified OK")
        else:
            print("[memory] WARNING: user_id not found on server — memory disabled")
            memory_server_client = MemoryServerClient(base_url="", user_id="")
    else:
        missing = [k for k, v in [("MINDMATE_SERVER_URL", config.memory_server_url), ("MINDMATE_USER_ID", config.memory_user_id), ("MINDMATE_API_KEY", config.memory_api_key)] if not v]
        print(f"[memory] sync disabled — 설정 누락: {', '.join(missing)}")
    wake_detector = create_wakeword_detector(config)

    print(
        f"[idle] waiting for {config.profile.wake_engine}: "
        f"{', '.join(config.profile.wake_phrases)}"
    )

    while True:
        if pending_text:
            print(f"[character] continuing with {current_character_id}")
        else:
            detected_phrase = await wake_detector.wait_for_wake_phrase()
            print(f"[wakeword] {detected_phrase}")

        memory_server_client = MemoryServerClient(
            base_url=config.memory_server_url,
            user_id=config.memory_user_id,
            api_key=config.memory_api_key,
            character_id=current_character_id,
        )
        set_memory_server_config(
            base_url=config.memory_server_url,
            user_id=config.memory_user_id,
            api_key=config.memory_api_key,
            character_id=current_character_id,
        )

        # 세션 시작 전에 active character memory pack을 가져와 instructions를 동적으로 생성한다.
        context = None
        if memory_server_client.enabled:
            try:
                context = await memory_server_client.get_memory_pack()
            except Exception as exc:
                print(f"[memory] memory pack fetch failed, using fallback instructions: {exc}")

        instructions, user_location = build_instructions(
            context,
            fallback_instructions=config.profile.instructions,
        )

        if user_location:
            set_default_location(user_location)

        client = RealtimeClient(
            RealtimeClientOptions(
                api_key=config.api_key,
                model=config.model,
                voice=config.profile.voice,
                instructions=instructions,
                language=config.profile.language,
                transcription_prompt=config.profile.transcription_prompt,
                barge_in_enabled=barge_in_enabled,
                transcribe_model=config.transcribe_model,
                reasoning_effort=config.reasoning_effort,
                tools=tuple(TOOL_DEFINITIONS),
            )
        )
        audio_io = SoundDeviceAudioIO(
            sample_rate=config.profile.sample_rate,
            chunk_ms=config.profile.chunk_ms,
            input_device=config.profile.input_device,
            output_device=config.profile.output_device,
        )

        reason, transcript, requested_character_id, replay_text = await run_console_session(
            client,
            audio_io,
            idle_timeout_seconds=config.profile.awake_idle_seconds,
            barge_in_enabled=barge_in_enabled,
            memory_server_client=memory_server_client,
            initial_text=pending_text,
        )
        pending_text = None

        if reason == "switch" and requested_character_id:
            current_character_id = requested_character_id
            pending_text = replay_text or turns_to_text(transcript)
            print(f"[character] switched -> {current_character_id}")
            await asyncio.sleep(0.2)
            continue

        if memory_server_client.enabled and transcript:
            try:
                await memory_server_client.save_session(transcript, extract=True)
                print("[memory] session saved and extraction requested")
            except Exception as exc:
                print(f"[memory] session save/extract failed: {exc}")

        if reason == "exit":
            break

        await asyncio.sleep(0.8)

        print(
            f"[idle] waiting for {config.profile.wake_engine}: "
            f"{', '.join(config.profile.wake_phrases)}"
        )


def turns_to_text(turns: list[dict[str, str]]) -> str:
    return "\n".join(
        f"{turn.get('role', 'user')}: {turn.get('text', '')}"
        for turn in turns
        if turn.get("text")
    )


if __name__ == "__main__":
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        print("\n[shutdown] Mindmate stopped by user.")
