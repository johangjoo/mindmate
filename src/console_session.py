from __future__ import annotations

import asyncio
import base64
import json
import time
from collections.abc import Callable
from typing import Any, Literal

from audio.sounddevice_io import SoundDeviceAudioIO
from memory_server_client import MemoryServerClient
from realtime_client import RealtimeClient
from spoken_response import prepare_spoken_tts_text, split_spoken_tts_text
from tts_client import CosyVoiceTTSClient
from console_input import poll_console_command
from ui_bridge import KioskBridge
import tools as local_tools


SessionExitReason = Literal["sleep", "exit", "switch", "error"]
_TTS_ERROR_NOTICE = "음성을 재생하지 못했습니다. 음성 서버 연결을 확인해 주세요."


async def run_console_session(
    client: RealtimeClient,
    audio_io: SoundDeviceAudioIO,
    idle_timeout_seconds: int,
    barge_in_enabled: bool,
    character_id: str = "study",
    memory_server_client: MemoryServerClient | None = None,
    initial_text: str | None = None,
    tts_client: CosyVoiceTTSClient | None = None,
    tts_max_chars: int = 180,
    ui: KioskBridge | None = None,
) -> tuple[SessionExitReason, list[dict[str, str]], str | None, str | None]:
    print("Connecting to OpenAI Realtime API...")
    try:
        await client.connect()
        audio_io.set_status_callback(lambda message: print(f"\n[audio] {message}"))
        await audio_io.start()
    except BaseException:
        try:
            await audio_io.stop()
        finally:
            await client.close()
        raise

    print("Connected. Microphone audio is streaming in real time.")
    print("User transcripts and assistant transcripts will be printed here.")
    if tts_client is None:
        print("Assistant audio will play directly from the Realtime API.")
    else:
        print("Realtime text responses will play through the CosyVoice TTS server.")
    print("Type /sleep to return to wakeword standby mode.")
    print("Type /exit to close the program.")

    last_user_text = ""
    assistant_audio_line_open = False
    assistant_text_line_open = False
    assistant_block_until = 0.0
    playback_cooldown_seconds = 0.6
    current_assistant_item_id: str | None = None
    current_assistant_content_index = 0
    response_requested_for_transcript = ""
    last_activity_at = time.monotonic()
    session_turns: list[dict[str, str]] = []
    end_session_event = asyncio.Event()
    should_end_session = False
    requested_character_id: str | None = None
    switch_replay_text: str | None = None
    tts_interrupted_by_user = False
    tts_stream_lock = asyncio.Lock()
    tts_tasks: set[asyncio.Task[None]] = set()
    pending_response_texts: list[str] = []
    phase = "listening"

    def set_phase(value: str) -> None:
        nonlocal phase
        phase = value
        refresh_display()

    def refresh_display() -> None:
        if ui is not None:
            # Playback can continue after response.done / the last TTS chunk.
            mode = "speaking" if audio_io.get_buffered_output_duration() > 0 else phase
            if mode == "listening" and tts_is_active():
                mode = "thinking"
            ui.update(mode=mode)

    def tts_is_active() -> bool:
        return any(not task.done() for task in tts_tasks)

    async def play_tts(text: str) -> None:
        nonlocal assistant_block_until
        nonlocal last_activity_at

        if tts_client is None:
            return

        try:
            async with tts_stream_lock:
                print("[tts] synthesizing...", flush=True)
                for chunk in split_spoken_tts_text(text, max_chars=tts_max_chars):
                    async for pcm16 in tts_client.stream_pcm(chunk, character_id=character_id):
                        audio_duration = audio_io.queue_output_audio(pcm16)
                        if ui is not None and ui.state["notice"] == _TTS_ERROR_NOTICE:
                            ui.update(notice="")
                        refresh_display()
                        now = time.monotonic()
                        last_activity_at = now
                        if not barge_in_enabled:
                            assistant_block_until = max(assistant_block_until, now) + audio_duration
                print("[tts] playback queued", flush=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"\n[tts error] {exc}")
            if ui is not None:
                ui.update(notice=_TTS_ERROR_NOTICE)
        finally:
            if not barge_in_enabled:
                assistant_block_until = max(
                    assistant_block_until,
                    time.monotonic()
                    + audio_io.get_buffered_output_duration()
                    + playback_cooldown_seconds,
                )

    def schedule_tts(text: str) -> None:
        task = asyncio.create_task(play_tts(text))
        tts_tasks.add(task)
        task.add_done_callback(tts_tasks.discard)

    def cancel_tts_playback() -> None:
        for task in tuple(tts_tasks):
            task.cancel()
        audio_io.clear_output_audio()
        audio_io.reset_output_tracking()

    async def handle_event(event: dict[str, Any]) -> None:
        nonlocal last_user_text
        nonlocal assistant_audio_line_open
        nonlocal assistant_text_line_open
        nonlocal assistant_block_until
        nonlocal last_activity_at
        nonlocal current_assistant_item_id
        nonlocal current_assistant_content_index
        nonlocal response_requested_for_transcript
        nonlocal should_end_session
        nonlocal requested_character_id
        nonlocal switch_replay_text
        nonlocal tts_interrupted_by_user
        nonlocal pending_response_texts

        event_type = str(event.get("type", ""))

        if event_type in {"session.created", "session.updated"}:
            return

        if event_type == "response.created":
            pending_response_texts = []
            set_phase("thinking")
            return

        if event_type == "input_audio_buffer.speech_started":
            if (
                barge_in_enabled
                and tts_client is not None
                and (
                    tts_is_active()
                    or audio_io.get_buffered_output_duration() > 0
                )
            ):
                cancel_tts_playback()
                tts_interrupted_by_user = True
                print("\n[tts interrupted] 사용자 발화를 감지해 재생을 중단했습니다.")
            if barge_in_enabled and current_assistant_item_id is not None:
                played_ms = audio_io.get_played_output_duration_ms()
                audio_io.clear_output_audio()
                await client.truncate_conversation_item(
                    item_id=current_assistant_item_id,
                    content_index=current_assistant_content_index,
                    audio_end_ms=played_ms,
                )
                audio_io.reset_output_tracking()
                current_assistant_item_id = None
                current_assistant_content_index = 0
            last_activity_at = time.monotonic()
            set_phase("listening")
            print("\n[user speech detected]")
            return

        if event_type == "input_audio_buffer.speech_stopped":
            set_phase("thinking")
            return

        if event_type == "conversation.item.input_audio_transcription.completed":
            transcript = str(event.get("transcript", "")).strip()
            if should_ignore_transcript(transcript):
                last_user_text = ""
                response_requested_for_transcript = ""
                print(f"\n[ignored transcript] {transcript}")
                set_phase("listening")
                return

            if transcript and transcript != last_user_text:
                last_user_text = transcript
                last_activity_at = time.monotonic()
                print(f"\nuser> {transcript}")
                if tts_interrupted_by_user and _is_interrupt_only(transcript):
                    tts_interrupted_by_user = False
                    response_requested_for_transcript = ""
                    print("[tts interrupted] 대화를 종료하지 않고 다음 발화를 기다립니다.")
                    set_phase("listening")
                    return
                tts_interrupted_by_user = False
                session_turns.append({"role": "user", "text": transcript})
                if _is_farewell(transcript):
                    should_end_session = True
                    print("[session end requested] 종료 명령을 인식했습니다.")
            if transcript and transcript != response_requested_for_transcript:
                set_phase("thinking")
                await client.create_response()
                response_requested_for_transcript = transcript
            return

        if event_type == "conversation.item.input_audio_transcription.failed":
            print(f"\n[user transcription failed] {event}")
            set_phase("listening")
            return

        if event_type == "response.output_audio.delta":
            delta = str(event.get("delta", ""))
            if delta:
                item_id = str(event.get("item_id", "")).strip() or None
                content_index = int(event.get("content_index", 0))
                if item_id and item_id != current_assistant_item_id:
                    current_assistant_item_id = item_id
                    current_assistant_content_index = content_index
                    audio_io.reset_output_tracking()
                audio_duration = audio_io.queue_output_audio(base64.b64decode(delta))
                refresh_display()
                now = time.monotonic()
                last_activity_at = now
                if not barge_in_enabled:
                    assistant_block_until = max(assistant_block_until, now) + audio_duration
                return

        if event_type == "response.output_audio_transcript.delta":
            delta = str(event.get("delta", ""))
            if delta:
                last_activity_at = time.monotonic()
                if not assistant_audio_line_open:
                    print("\nassistant> ", end="", flush=True)
                    assistant_audio_line_open = True
                print(delta, end="", flush=True)
            return

        if event_type == "response.output_audio_transcript.done":
            transcript = str(event.get("transcript", "")).strip()
            if transcript and not assistant_audio_line_open:
                print(f"\nassistant> {transcript}")
            elif assistant_audio_line_open:
                print("", flush=True)
            if transcript:
                session_turns.append({"role": "assistant", "text": transcript})
            assistant_audio_line_open = False
            last_activity_at = time.monotonic()
            return

        if event_type == "response.output_text.delta":
            delta = str(event.get("delta", ""))
            if delta:
                last_activity_at = time.monotonic()
                if not assistant_text_line_open and not assistant_audio_line_open:
                    print("\nassistant> ", end="", flush=True)
                    assistant_text_line_open = True
                print(delta, end="", flush=True)
            return

        if event_type == "response.output_text.done":
            text = str(event.get("text", "")).strip()
            if text and not assistant_text_line_open and not assistant_audio_line_open:
                print(f"\nassistant> {text}")
            elif assistant_text_line_open:
                print("", flush=True)
            if text:
                pending_response_texts.append(text)
            assistant_text_line_open = False
            last_activity_at = time.monotonic()
            return

        if event_type == "response.done":
            if assistant_audio_line_open or assistant_text_line_open:
                print("", flush=True)
            assistant_audio_line_open = False
            assistant_text_line_open = False
            response_requested_for_transcript = ""
            if not barge_in_enabled:
                assistant_block_until = max(
                    assistant_block_until,
                    time.monotonic()
                    + audio_io.get_buffered_output_duration()
                    + playback_cooldown_seconds,
                )
            last_activity_at = time.monotonic()

            # tool call 처리: response 안에 function_call 항목이 있으면 실행하고 결과를 돌려준다.
            outputs: list[dict[str, Any]] = event.get("response", {}).get("output", [])
            function_calls = [item for item in outputs if item.get("type") == "function_call"]
            if function_calls:
                if pending_response_texts:
                    print("[voice] 도구 호출 전 안내 문구는 재생하지 않습니다.")
                pending_response_texts = []
                set_phase("thinking")
                should_create_followup_response = True
                for fc in function_calls:
                    tool_name = str(fc.get("name", ""))
                    call_id = str(fc.get("call_id", ""))
                    try:
                        arguments = json.loads(fc.get("arguments", "{}"))
                    except json.JSONDecodeError:
                        arguments = {}
                    result = await asyncio.to_thread(local_tools.execute, tool_name, arguments)
                    if result.get("action") == "end_session":
                        should_end_session = True
                    elif result.get("action") == "switch_character":
                        candidate = str(result.get("character_id") or "").strip()
                        if candidate:
                            requested_character_id = candidate
                            switch_replay_text = last_user_text or latest_user_turn_text(session_turns)
                            should_create_followup_response = False
                            end_session_event.set()
                    await client.send_event({
                        "type": "conversation.item.create",
                        "item": {
                            "type": "function_call_output",
                            "call_id": call_id,
                            "output": json.dumps(result, ensure_ascii=False),
                        },
                    })
                last_activity_at = time.monotonic()
                if should_create_followup_response:
                    await client.create_response()
            elif should_end_session:
                pending_response_texts = []
                end_session_event.set()
            else:
                for text in pending_response_texts:
                    session_turns.append({"role": "assistant", "text": text})
                    if tts_client is not None:
                        spoken_text = prepare_spoken_tts_text(text)
                        if spoken_text != text:
                            print(
                                f"[tts] 음성용 응답을 {len(text)}자에서 "
                                f"{len(spoken_text)}자로 정리했습니다."
                            )
                        schedule_tts(spoken_text)
                pending_response_texts = []
                set_phase("listening")
            return

        if event_type == "error":
            print(f"\n[server error] {event}")
            if ui is not None:
                ui.update(notice="음성 응답에 오류가 발생했습니다. 다시 말씀해 주세요.")
            set_phase("listening")

    receiver_task = asyncio.create_task(client.receive_forever(handle_event))
    uplink_task = asyncio.create_task(
        stream_microphone_audio(
            client,
            audio_io,
            should_block_microphone=(
                (lambda: False)
                if barge_in_enabled
                else (
                    lambda: tts_is_active()
                    or time.monotonic() < assistant_block_until
                )
            ),
        )
    )

    exit_reason: SessionExitReason = "sleep"
    try:
        if initial_text and initial_text.strip():
            set_phase("thinking")
            text = initial_text.strip()
            last_user_text = text
            response_requested_for_transcript = text
            session_turns.append({"role": "user", "text": text})
            print(f"\nuser> {text}")
            await client.send_event({
                "type": "conversation.item.create",
                "item": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": text}],
                },
            })
            await client.create_response()

        while True:
            refresh_display()
            if ui is not None and (requested := ui.take_character_request()):
                if requested != character_id:
                    requested_character_id = requested
                    switch_replay_text = ""  # Touch selects a role, not a repeated utterance.
                    cancel_tts_playback()
                    ui.update(mode="connecting")
                    exit_reason = "switch"
                    break
                ui.activate_character(character_id)

            # A disconnected receiver must not leave a microphone-only session alive.
            for task in (receiver_task, uplink_task):
                if task.done():
                    error = task.exception() if not task.cancelled() else None
                    print(f"\n[voice connection ended] {error or 'connection closed'}")
                    if ui is not None:
                        ui.update(mode="error", notice="음성 연결이 끊겼습니다. 호출어로 다시 시작해 주세요.")
                    exit_reason = "error"
                    break
            if exit_reason == "error":
                break
            if end_session_event.is_set():
                if requested_character_id:
                    print(f"\n[character switch] {requested_character_id} 캐릭터로 세션을 다시 시작합니다.")
                    deadline = time.monotonic() + 3.0
                    while (
                        tts_is_active() or audio_io.get_buffered_output_duration() > 0
                    ) and time.monotonic() < deadline:
                        await asyncio.sleep(0.1)
                    exit_reason = "switch"
                    break
                print("\n[session end] 사용자 요청으로 세션 종료.")
                # 작별 인사 오디오가 끝날 때까지 대기 (최대 10초)
                deadline = time.monotonic() + 10.0
                while (
                    tts_is_active() or audio_io.get_buffered_output_duration() > 0
                ) and time.monotonic() < deadline:
                    await asyncio.sleep(0.1)
                exit_reason = "sleep"
                break

            if time.monotonic() - last_activity_at >= idle_timeout_seconds:
                if phase == "thinking" or tts_is_active() or audio_io.get_buffered_output_duration() > 0:
                    last_activity_at = time.monotonic()
                else:
                    print("\n[idle timeout] Returning to wakeword standby mode.")
                    exit_reason = "sleep"
                    break

            line = poll_console_command()
            if not line:
                await asyncio.sleep(0.1)
                continue
            if line == "/exit":
                exit_reason = "exit"
                break
            if line == "/sleep":
                break
    finally:
        receiver_task.cancel()
        uplink_task.cancel()
        for task in tuple(tts_tasks):
            task.cancel()
        await asyncio.gather(*tts_tasks, return_exceptions=True)
        # 태스크 취소 전에 오디오 스트림을 먼저 중단해 입력 큐 오버플로우를 방지한다.
        try:
            await audio_io.stop()
        finally:
            await asyncio.gather(receiver_task, uplink_task, return_exceptions=True)
            await client.close()

    return (
        exit_reason,
        session_turns,
        requested_character_id,
        switch_replay_text,
    )


async def stream_microphone_audio(
    client: RealtimeClient,
    audio_io: SoundDeviceAudioIO,
    should_block_microphone: Callable[[], bool],
) -> None:
    while True:
        chunk = await audio_io.read_input_chunk()
        if should_block_microphone():
            continue
        await client.send_input_audio(chunk.pcm16)


_FAREWELL_KEYWORDS = (
    "이제 그만", "이제그만", "이제 그만 가봐", "이제그만가봐",
    "그만할게", "그만 할게", "들어가 볼게", "들어갈게",
    "잘게", "자야겠다", "꺼줘", "종료해줘", "끊을게", "끝낼게",
    "이만 할게", "이만할게", "오늘은 여기까지", "대화 끝",
    "나 갈게", "가볼게", "그만하자",
)

_FAREWELL_EXACT_COMMANDS = {
    "종료",
    "종료해",
    "종료 해",
    "대화 종료",
    "대화종료",
}

_INTERRUPT_ONLY_COMMANDS = {
    "그만",
    "잠깐",
    "잠깐만",
    "멈춰",
    "멈춰 줘",
    "멈춰줘",
}


def _is_farewell(transcript: str) -> bool:
    normalized = " ".join(transcript.strip().split())
    if not normalized:
        return False
    if normalized in _FAREWELL_EXACT_COMMANDS:
        return True
    return any(keyword in normalized for keyword in _FAREWELL_KEYWORDS)


def _is_interrupt_only(transcript: str) -> bool:
    normalized = " ".join(transcript.strip().split())
    return normalized in _INTERRUPT_ONLY_COMMANDS


def latest_user_turn_text(turns: list[dict[str, str]]) -> str | None:
    for turn in reversed(turns):
        if turn.get("role") == "user" and turn.get("text"):
            return turn["text"]
    return None


def should_ignore_transcript(transcript: str) -> bool:
    normalized = " ".join(transcript.strip().split())
    if not normalized:
        return True

    leaked_prompt_keywords = (
        "시그널음성",
        "인사하세요",
        "인사하십쇼",
        "인사",
        "배경 소음",
        "기계음",
        "사용자 발화로 만들지",
    )
    if any(keyword in normalized for keyword in leaked_prompt_keywords):
        return True

    return len(normalized) == 1
