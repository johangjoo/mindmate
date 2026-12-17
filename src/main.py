from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

# Script entry points also need root packages (gesture/proactive).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audio.sounddevice_io import SoundDeviceAudioIO
from config import AppConfig, load_config, read_bool_env
from console_session import run_console_session
from gesture_input import GestureInput
from pir_input import watch_pir
from memory_server_client import MemoryServerClient, MemoryContextUnavailable
from realtime_client import RealtimeClient, RealtimeClientOptions
from session_prompt import build_instructions
from reply_language import LanguageSettings, TOOL as LANGUAGE_TOOL, instructions_for
from spoken_response import add_spoken_tts_instructions
from tts_client import CosyVoiceTTSClient
from tools import TOOL_DEFINITIONS, set_default_location, set_memory_server_config
from wakeword.factory import create_wakeword_detector
from wakeword.phrases import fetch_wake_profile, robot_wake_phrases
from ui_bridge import KioskBridge, wait_for_wake


async def _main() -> None:
    ui = KioskBridge(os.getenv("MINDMATE_CHARACTER_ID", "study").strip() or "study",
                     pi_mode=os.getenv("MINDMATE_PROFILE", "pc").strip().lower() == "pi")
    enabled = read_bool_env("MINDMATE_UI_ENABLED", os.getenv("MINDMATE_PROFILE", "pc").lower() == "pi")
    if enabled:
        await ui.start()
        print(f"[display] http://127.0.0.1:{ui.port}")
    pir_task = None
    avatar_sync = None
    languages = None
    try:
        config = load_config()
        languages = LanguageSettings.configure(config, ui)
        if enabled and config.profile_name == "pi":
            from avatar_client import AvatarSync
            try:
                avatar_sync = AvatarSync.from_config(config, ui)
                avatar_sync.start()
            except (ValueError, OSError):
                ui.update(avatar_status="error", avatar_notice="캐릭터 계정 연결 확인 필요")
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
        if languages is not None:
            await languages.close()
        if avatar_sync is not None:
            await avatar_sync.close()
        if pir_task is not None:
            pir_task.cancel()
            await asyncio.gather(pir_task, return_exceptions=True)
        await ui.close()


@asynccontextmanager
async def _idle_wake_sync(config: AppConfig, memory: MemoryServerClient, detector):
    """Keep Pi Sherpa in sync only while the microphone waits for a call."""
    if (config.profile_name != "pi" or config.profile.wake_engine != "sherpa"
            or not memory.enabled or not hasattr(detector, "set_wake_phrases")):
        yield
        return

    async def refresh():
        failed = False
        while True:
            try:
                # The authenticated lookup also verifies the account after a boot-time outage.
                name, aliases = await fetch_wake_profile(config)
                phrases = robot_wake_phrases(name, config.profile.wake_phrases, aliases)
                if detector.set_wake_phrases(phrases):
                    print(f"[wakeword] account phrases updated ({len(phrases)})")
                failed = False
            except Exception as exc:
                if not failed:
                    print(f"[wakeword] keeping previous phrases ({type(exc).__name__})")
                failed = True
            await asyncio.sleep(8)

    task = asyncio.create_task(refresh())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def _run(config: AppConfig, ui: KioskBridge) -> None:
    pi_mode = config.profile_name == "pi"
    tts_client: CosyVoiceTTSClient | None = None
    if config.output_mode == "cosyvoice_tts":
        tts_client = CosyVoiceTTSClient.from_config(config)
        if pi_mode:
            # A remote service outage must leave the kiosk and wakeword alive.
            # Retry on the next explicit conversation instead of restarting the
            # entire application or selecting a different voice model.
            await verify_pi_tts(tts_client, ui)
        else:
            await tts_client.verify()
        if pi_mode:
            print("[output] using saved account voice at each conversation start")
        else:
            print(f"[output] external TTS (model={tts_client.tts_model})")
    else:
        print("[output] realtime_audio")
    profile_barge_in_enabled = (
        config.profile.aec_enabled and config.profile.barge_in_enabled
    )
    if tts_client and config.tts_barge_in_enabled and not config.profile.aec_enabled:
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
        print("[memory] 계정 연결 확인 중")
        if await memory_server_client.verify():
            print("[memory] user verified OK")
        else:
            print("[memory] WARNING: verification failed; will retry at session start")
            ui.update(notice="기억 서버 연결을 확인해 주세요. 대화 시작 시 다시 연결합니다.")
    else:
        missing = [k for k, v in [("MINDMATE_SERVER_URL", config.memory_server_url), ("MINDMATE_USER_ID", config.memory_user_id), ("MINDMATE_API_KEY", config.memory_api_key)] if not v]
        print(f"[memory] sync disabled — 설정 누락: {', '.join(missing)}")
        ui.update(notice="기억 서버 설정이 없어 기억을 불러오거나 저장할 수 없습니다.")
    wake_detector = await asyncio.to_thread(create_wakeword_detector, config, prefer_name=pi_mode)
    proactive = None
    shared_camera = None
    if read_bool_env('MINDMATE_PROACTIVE_ENABLED',False):
        if pi_mode:
            from proactive.pi_runtime import PiProactiveRuntime as Runtime
        else:
            from proactive.runtime import ProactiveRuntime as Runtime
        shared_camera = GestureInput.from_env(profile_name=config.profile_name,
                                              controllable=pi_mode, hand_enabled=not pi_mode)
        if shared_camera is not None:
            shared_camera.share_frames = True
        try:
            proactive = Runtime.from_env(config,shared_camera,ui)
            if proactive.speak and tts_client is None:
                raise ValueError('proactive speech currently requires cosyvoice_tts')
            proactive.start()
        except Exception:
            wake_detector.close()
            raise

    scene = None
    if pi_mode and proactive is None:
        from pi_scene import PiSceneAnalysis
        scene = PiSceneAnalysis(config, ui)

    idle_message = f"[idle] waiting for {config.profile.wake_engine}"
    if not pi_mode:
        idle_message += f": {', '.join(config.profile.wake_phrases)}"
    print(idle_message)

    try:
        while True:
            notification = None
            if continue_session:
                print(f"[character] continuing with {current_character_id}")
            else:
                ui.update(mode="idle")
                async with _idle_wake_sync(config, memory_server_client, wake_detector):
                    detected_phrase = await wait_for_wake(wake_detector, ui,
                        gesture_factory=lambda: GestureInput.from_env(profile_name=config.profile_name),
                        proactive=proactive, scene=scene)
                if detected_phrase == '__proactive__':
                    notification, proactive.pending = proactive.pending, None
                if not pi_mode:
                    print(f"[wakeword] {detected_phrase}")
            continue_session = False
            if requested := ui.take_character_request():
                ui.activate_character(requested)
                pending_text = None
            current_character_id = ui.character_id
            ui.update(mode="connecting")
            # Do not wait for the background snapshot/heartbeat request before
            # arming STOP for a new conversation.
            if shared_camera is not None and shared_camera.controllable:
                shared_camera.set_hand_enabled(True)
            # The setting applies to the whole conversation, even if a browser
            # reconnects or the preference is changed after it has started.
            save_memory = not pi_mode or ui.state.get('memory_enabled', True) is True
            conversation_tts = tts_client
            voice = config.profile.voice
            if pi_mode and tts_client is not None:
                output = await verify_pi_tts(tts_client, ui)
                if output is None:
                    ui.update(mode="idle")
                    continue
                if isinstance(output, str):
                    voice, conversation_tts = output, None
                else:
                    conversation_tts = output
            barge_in_enabled = profile_barge_in_enabled or (
                conversation_tts is not None and config.tts_barge_in_enabled)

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

            try:
                context = await load_session_memory(memory_server_client, ui, required=pi_mode)
                document_scope = None
                if pi_mode:
                    context, document_scope = _pi_session_context(context)
            except MemoryContextUnavailable as exc:
                print(f"[memory] session start blocked: {exc}")
                ui.update(mode="idle", memory_status="error", notice=str(exc))
                continue

            documents_only = document_scope is not None and not document_scope["use_memory"]
            if documents_only and notification is not None:
                # A wake phrase is still allowed, but never read a personal reminder.
                ui.update(mode="idle", notice="문서 전용 대화에서는 자동 알림을 읽지 않습니다.")
                continue

            instructions, user_location = build_instructions(
                context,
                fallback_instructions=config.profile.instructions,
            )
            if conversation_tts is not None:
                instructions = add_spoken_tts_instructions(instructions)
            session_tools = tuple(TOOL_DEFINITIONS)
            if document_scope is not None:
                from document_search import tools_for_scope, with_document_rules
                session_tools = tools_for_scope(session_tools, document_scope)
                instructions = with_document_rules(instructions, document_scope)
            languages = getattr(ui, "languages", None)
            language_session = await languages.begin(instructions) if languages else None
            instructions = language_session.instructions if language_session else instructions_for(instructions, "ko")
            prompt_log_path = write_realtime_prompt_log(
                profile_name=config.profile_name,
                model=config.model,
                voice=voice,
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
                    voice=voice,
                    instructions=instructions,
                    language="",
                    transcription_prompt="",
                    barge_in_enabled=barge_in_enabled,
                    vad_threshold=config.profile.vad_threshold,
                    vad_prefix_padding_ms=(max(500, config.profile.vad_prefix_padding_ms)
                                           if pi_mode else config.profile.vad_prefix_padding_ms),
                    vad_silence_duration_ms=config.profile.vad_silence_duration_ms,
                    transcribe_model=config.transcribe_model,
                    reasoning_effort=config.reasoning_effort,
                    tools=session_tools + ((LANGUAGE_TOOL,) if language_session else ()),
                    output_modality=(
                        "text" if conversation_tts is not None else "audio"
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
                language_session=language_session,
                tts_client=conversation_tts,
                tts_max_chars=config.tts_max_chars,
                ui=ui,
                gesture_input=shared_camera or GestureInput.from_env(profile_name=config.profile_name),
                shared_gesture=shared_camera is not None,
                document_scope=document_scope,
                ease_qwen_ending=pi_mode and getattr(conversation_tts, "tts_model", None) == "qwen-1.7b",
                proactive=None if documents_only else proactive,
                notification=notification,
            )
            pending_text = None

            if memory_server_client.enabled and transcript and save_memory:
                ui.update(mode="saving")
                ui.update(memory_status="saving", memory_pending_count=None)
                try:
                    saved = await memory_server_client.save_session(transcript, extract=True)
                    status, pending = memory_save_status(saved)
                    ui.update(memory_status=status, memory_pending_count=pending)
                    print(f"[memory] {status}; pending={pending}")
                except Exception as exc:
                    print(f"[memory] session save/extract failed: {exc}")
                    ui.update(memory_status="error", memory_pending_count=None,
                              notice="대화 저장·기억 정리 상태를 확인하지 못했습니다. 원문 재전송 대기를 확인해 주세요.")
            elif pi_mode and not save_memory:
                ui.update(memory_status="disabled", memory_pending_count=None)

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

            print(idle_message)
    finally:
        if scene is not None:
            await scene.close()
        if proactive is not None:
            await proactive.close()
        wake_detector.close()


async def verify_pi_tts(client: CosyVoiceTTSClient, ui: KioskBridge) -> CosyVoiceTTSClient | str | None:
    ui.update(tts_status="연결 확인 중", tts_model=None)
    try:
        selected = await client.with_account_voice()
        if isinstance(selected, str):
            ui.update(tts_status="계정 설정 확인", tts_model="Realtime · " + selected)
            return selected
        await selected.verify()
    except Exception as exc:
        print(f"[tts] connection unavailable: {type(exc).__name__}")
        ui.update(tts_status="연결 실패", notice="음성 서버 연결 실패. 다음 대화 시작 때 다시 확인합니다.")
        return None
    # This confirms the public gateway. The actual synthesis response must also
    # pass X-TTS-Model validation before any PCM is played.
    ui.update(tts_status="서버 연결됨", tts_model=selected.tts_model)
    return selected


async def load_session_memory(client: MemoryServerClient, ui: KioskBridge, *, required: bool):
    if not client.enabled:
        if required:
            raise MemoryContextUnavailable("기억 서버 설정이 없습니다. 계정 연결을 확인해 주세요.")
        return None
    ui.update(memory_status="loading", memory_pending_count=None)
    try:
        context = await client.get_memory_pack()
        if required and (not isinstance(context, dict) or not isinstance(context.get('text'), str) or not context['text'].strip()):
            raise MemoryContextUnavailable("공통 기억 응답을 확인하지 못했습니다. 다시 시작해 주세요.")
    except MemoryContextUnavailable:
        raise
    except Exception as exc:
        if not required:
            print(f"[memory] memory pack fetch failed, using fallback instructions: {exc}")
            ui.update(memory_status="error", notice="기억을 불러오지 못했습니다. 기본 대화로 시작합니다.")
            return None
        raise MemoryContextUnavailable("기억을 불러오지 못했습니다. 서버 연결을 확인하고 다시 시작해 주세요.") from exc
    ui.update(memory_status="ready" if context else "error",
              notice="" if context else "기억을 불러오지 못했습니다. 기본 대화로 시작합니다.")
    return context


def _pi_session_context(context: dict) -> tuple[dict, dict | None]:
    """Use one account snapshot for the prompt, tool list and actual tool calls."""
    user = context.get("user", {})
    if not isinstance(user, dict):
        raise MemoryContextUnavailable("계정 설정을 확인하지 못했습니다.")
    scope = user.get("document_search")
    if scope is None:
        return context, None
    # An invalid document selection must never open unrestricted personal tools.
    if (not isinstance(scope, dict) or type(scope.get("use_memory")) is not bool
            or not isinstance(scope.get("preset_id"), str) or not scope["preset_id"].strip()
            or not isinstance(scope.get("documents"), list) or not scope["documents"]
            or not all(isinstance(doc, dict) and isinstance(doc.get("name"), str)
                       and doc["name"].strip() and type(doc.get("pages")) is int and doc["pages"] > 0
                       for doc in scope["documents"])):
        raise MemoryContextUnavailable("문서 검색 설정을 확인하지 못했습니다.")
    if not scope["use_memory"]:
        # Limit the prompt to the same public fields as the document-only server response.
        context = {"user": {key: user.get(key) for key in ("user_name", "robot_name", "persona")}}
    return context, scope


def memory_save_status(saved):
    """Only a server acknowledgement may produce a successful kiosk state."""
    if not isinstance(saved, dict) or not saved.get('session_id'):
        raise ValueError('Missing raw session acknowledgement')
    queue = saved.get('memory_queue')
    if not isinstance(queue, dict) or type(queue.get('enqueued')) is not bool:
        raise ValueError('Missing queue acknowledgement')
    if not queue['enqueued']:
        return 'raw_saved', None
    result = saved.get('extract_result')
    if not isinstance(result, dict) or result.get('status') not in ('waiting', 'saved', 'busy'):
        raise ValueError('Missing consolidation status')
    pending = result.get('pending_count')
    if pending is not None and (type(pending) is not int or pending < 0):
        raise ValueError('Invalid pending count')
    return result['status'], pending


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
    log_dir_value = os.getenv("MINDMATE_PROMPT_LOG_DIR", "off").strip()
    if log_dir_value.lower() in {"", "0", "false", "off", "none", "no"}:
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
