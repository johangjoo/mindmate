from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path

# Script entry points also need root packages (gesture/proactive).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audio.sounddevice_io import SoundDeviceAudioIO
from config import AppConfig, load_config, read_bool_env
from console_session import run_console_session
from gesture_input import GestureInput
from pir_input import watch_pir
from memory_server_client import MemoryServerClient
from realtime_client import RealtimeClient, RealtimeClientOptions
from session_prompt import build_instructions
from spoken_response import add_spoken_tts_instructions
from tts_client import CosyVoiceTTSClient
from tools import TOOL_DEFINITIONS, set_default_location, set_memory_server_config
from wakeword.factory import create_wakeword_detector
from ui_bridge import KioskBridge, wait_for_wake


async def _main() -> None:
    ui = KioskBridge(os.getenv("MINDMATE_CHARACTER_ID", "study").strip() or "study")
    enabled = read_bool_env("MINDMATE_UI_ENABLED", os.getenv("MINDMATE_PROFILE", "pc").lower() == "pi")
    if enabled:
        await ui.start()
        print(f"[display] http://127.0.0.1:{ui.port}")
    pir_task = None
    try:
        config = load_config()
        if (enabled or read_bool_env('MINDMATE_PROACTIVE_ENABLED',False)) and read_bool_env("MINDMATE_PIR_ENABLED", config.profile_name == "pi"):
            pin = int(os.getenv("MINDMATE_PIR_PIN", "27"))
            if not 0 <= pin <= 27:
                raise ValueError("MINDMATE_PIR_PIN must be 0..27 (BCM)")
            pir_task = asyncio.create_task(watch_pir(ui, pin))
        await _run(config, ui)
    except Exception:
        ui.update(mode="error", notice="음성 프로그램 설정이나 장치 연결을 확인해 주세요.")
        if enabled:
            await asyncio.sleep(3)
        raise
    finally:
        if pir_task is not None:
            pir_task.cancel()
            await asyncio.gather(pir_task, return_exceptions=True)
        await ui.close()


async def _run(config: AppConfig, ui: KioskBridge) -> None:
    tts_client: CosyVoiceTTSClient | None = None
    if config.output_mode == "cosyvoice_tts":
        tts_client = CosyVoiceTTSClient.from_config(config)
        health = await tts_client.verify()
        print(
            f"[output] cosyvoice_tts -> {config.tts_server_url} "
            f"(model={health.get('model', 'unknown')})"
        )
    else:
        print("[output] realtime_audio")
    profile_barge_in_enabled = (
        config.profile.aec_enabled and config.profile.barge_in_enabled
    )
    tts_barge_in_enabled = (
        config.output_mode == "cosyvoice_tts" and config.tts_barge_in_enabled
    )
    barge_in_enabled = profile_barge_in_enabled or tts_barge_in_enabled
    if tts_barge_in_enabled and not config.profile.aec_enabled:
        print("[barge-in] TTS interruption enabled without AEC; use a headset to avoid echo.")
    current_character_id = ui.character_id
    pending_text: str | None = None
    continue_session = False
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
            print("[memory] WARNING: verification failed; will retry at session start")
            ui.update(notice="기억 서버 연결을 확인해 주세요. 대화 시작 시 다시 연결합니다.")
    else:
        missing = [k for k, v in [("MINDMATE_SERVER_URL", config.memory_server_url), ("MINDMATE_USER_ID", config.memory_user_id), ("MINDMATE_API_KEY", config.memory_api_key)] if not v]
        print(f"[memory] sync disabled — 설정 누락: {', '.join(missing)}")
        ui.update(notice="기억 서버 설정이 없어 기억을 불러오거나 저장할 수 없습니다.")
    wake_detector = await asyncio.to_thread(create_wakeword_detector, config)
    proactive = None
    shared_camera = None
    if read_bool_env('MINDMATE_PROACTIVE_ENABLED',False):
        from proactive.runtime import ProactiveRuntime
        shared_camera = GestureInput.from_env(profile_name=config.profile_name)
        if shared_camera is not None:
            shared_camera.share_frames = True
        try:
            proactive = ProactiveRuntime.from_env(config,shared_camera,ui)
            if proactive.speak and tts_client is None:
                raise ValueError('proactive speech currently requires cosyvoice_tts')
            proactive.start()
        except Exception:
            wake_detector.close()
            raise

    print(
        f"[idle] waiting for {config.profile.wake_engine}: "
        f"{', '.join(config.profile.wake_phrases)}"
    )

    try:
        while True:
            notification = None
            if continue_session:
                print(f"[character] continuing with {current_character_id}")
            else:
                ui.update(mode="idle")
                detected_phrase = await wait_for_wake(wake_detector, ui,
                    gesture_factory=lambda: GestureInput.from_env(profile_name=config.profile_name), proactive=proactive)
                if detected_phrase == '__proactive__':
                    notification, proactive.pending = proactive.pending, None
                print(f"[wakeword] {detected_phrase}")
            continue_session = False
            if requested := ui.take_character_request():
                ui.activate_character(requested)
                pending_text = None
            current_character_id = ui.character_id
            ui.update(mode="connecting")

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
                    ui.update(notice="" if context else "기억을 불러오지 못했습니다. 기본 대화로 시작합니다.")
                except Exception as exc:
                    print(f"[memory] memory pack fetch failed, using fallback instructions: {exc}")
                    ui.update(notice="기억을 불러오지 못했습니다. 기본 대화로 시작합니다.")

            instructions, user_location = build_instructions(
                context,
                fallback_instructions=config.profile.instructions,
            )
            if config.output_mode == "cosyvoice_tts":
                instructions = add_spoken_tts_instructions(instructions)
            prompt_log_path = write_realtime_prompt_log(
                profile_name=config.profile_name,
                model=config.model,
                voice=config.profile.voice,
                user_id=config.memory_user_id,
                character_id=current_character_id,
                server_url=config.memory_server_url,
                instructions=instructions,
            )
            if prompt_log_path:
                print(f"[prompt] saved -> {prompt_log_path}")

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
                    vad_threshold=config.profile.vad_threshold,
                    vad_prefix_padding_ms=config.profile.vad_prefix_padding_ms,
                    vad_silence_duration_ms=config.profile.vad_silence_duration_ms,
                    transcribe_model=config.transcribe_model,
                    reasoning_effort=config.reasoning_effort,
                    tools=tuple(TOOL_DEFINITIONS),
                    output_modality=(
                        "text" if config.output_mode == "cosyvoice_tts" else "audio"
                    ),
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
                character_id=current_character_id,
                memory_server_client=memory_server_client,
                initial_text=pending_text,
                tts_client=tts_client,
                tts_max_chars=config.tts_max_chars,
                ui=ui,
                gesture_input=shared_camera or GestureInput.from_env(profile_name=config.profile_name),
                shared_gesture=shared_camera is not None,
                proactive=proactive,
                notification=notification,
            )
            pending_text = None

            if memory_server_client.enabled and transcript:
                ui.update(mode="saving")
                try:
                    await memory_server_client.save_session(transcript, extract=True)
                    print("[memory] session saved and extraction requested")
                except Exception as exc:
                    print(f"[memory] session save/extract failed: {exc}")
                    ui.update(notice="대화 저장 또는 기억 추출을 완료하지 못했습니다. 로그를 확인해 주세요.")

            if reason == "switch" and requested_character_id:
                current_character_id = requested_character_id
                ui.activate_character(current_character_id)
                # Touch switches return an empty string: don't replay private dialogue.
                pending_text = replay_text if replay_text is not None else turns_to_text(transcript)
                continue_session = True
                print(f"[character] switched -> {current_character_id}")
                await asyncio.sleep(0.2)
                continue

            if reason == "exit":
                break

            await asyncio.sleep(0.8)

            print(
                f"[idle] waiting for {config.profile.wake_engine}: "
                f"{', '.join(config.profile.wake_phrases)}"
            )
    finally:
        if proactive is not None:
            await proactive.close()
        wake_detector.close()


def turns_to_text(turns: list[dict[str, str]]) -> str:
    return "\n".join(
        f"{turn.get('role', 'user')}: {turn.get('text', '')}"
        for turn in turns
        if turn.get("text")
    )


def write_realtime_prompt_log(
    *,
    profile_name: str,
    model: str,
    voice: str,
    user_id: str,
    character_id: str,
    server_url: str,
    instructions: str,
) -> Path | None:
    log_dir_value = os.getenv("MINDMATE_PROMPT_LOG_DIR", "logs/realtime_prompts").strip()
    if log_dir_value.lower() in {"0", "false", "off", "none", "no"}:
        return None

    project_root = Path(__file__).resolve().parents[1]
    log_dir = Path(log_dir_value)
    if not log_dir.is_absolute():
        log_dir = project_root / log_dir
    log_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    safe_character_id = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in character_id)
    path = log_dir / f"{timestamp}_{profile_name}_{safe_character_id}.md"
    content = "\n".join(
        [
            "# Realtime Prompt Log",
            "",
            f"- generated_at: {datetime.now().isoformat(timespec='seconds')}",
            f"- profile: {profile_name}",
            f"- model: {model}",
            f"- voice: {voice}",
            f"- user_id: {user_id}",
            f"- character_id: {character_id}",
            f"- memory_server_url: {server_url}",
            f"- instructions_chars: {len(instructions)}",
            "",
            "## Instructions",
            "",
            instructions,
            "",
        ]
    )
    path.write_text(content, encoding="utf-8")
    return path


if __name__ == "__main__":
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        print("\n[shutdown] Mindmate stopped by user.")
