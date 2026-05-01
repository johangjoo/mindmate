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
import tools as local_tools


SessionExitReason = Literal["sleep", "exit"]


async def run_console_session(
    client: RealtimeClient,
    audio_io: SoundDeviceAudioIO,
    idle_timeout_seconds: int,
    barge_in_enabled: bool,
    memory_server_client: MemoryServerClient | None = None,
) -> tuple[SessionExitReason, str]:
    print("Connecting to OpenAI Realtime API...")
    await client.connect()

    audio_io.set_status_callback(lambda message: print(f"\n[audio] {message}"))
    await audio_io.start()

    print("Connected. Microphone audio is streaming in real time.")
    print("User transcripts and assistant transcripts will be printed here.")
    print("Assistant audio will play through the configured output device.")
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
    session_transcripts: list[str] = []
    end_session_event = asyncio.Event()
    should_end_session = False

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

        event_type = str(event.get("type", ""))

        if event_type in {"session.created", "session.updated"}:
            return

        if event_type == "input_audio_buffer.speech_started":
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
            print("\n[user speech detected]")
            return

        if event_type == "conversation.item.input_audio_transcription.completed":
            transcript = str(event.get("transcript", "")).strip()
            if should_ignore_transcript(transcript):
                last_user_text = ""
                response_requested_for_transcript = ""
                print(f"\n[ignored transcript] {transcript}")
                return

            if transcript and transcript != last_user_text:
                last_user_text = transcript
                last_activity_at = time.monotonic()
                print(f"\nuser> {transcript}")
                session_transcripts.append(transcript)
                if _is_farewell(transcript):
                    should_end_session = True
            if transcript and transcript != response_requested_for_transcript:
                await client.create_response()
                response_requested_for_transcript = transcript
            return

        if event_type == "conversation.item.input_audio_transcription.failed":
            print(f"\n[user transcription failed] {event}")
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
                    await client.send_event({
                        "type": "conversation.item.create",
                        "item": {
                            "type": "function_call_output",
                            "call_id": call_id,
                            "output": json.dumps(result, ensure_ascii=False),
                        },
                    })
                last_activity_at = time.monotonic()
                await client.create_response()
            elif should_end_session:
                end_session_event.set()
            return

        if event_type == "error":
            print(f"\n[server error] {event}")

    receiver_task = asyncio.create_task(client.receive_forever(handle_event))
    uplink_task = asyncio.create_task(
        stream_microphone_audio(
            client,
            audio_io,
            should_block_microphone=(
                (lambda: False)
                if barge_in_enabled
                else (lambda: time.monotonic() < assistant_block_until)
            ),
        )
    )

    exit_reason: SessionExitReason = "sleep"
    # input() 스레드는 루프당 하나만 유지한다. shield로 재사용해 좀비 스레드 누적을 방지.
    input_task: asyncio.Task[str] = asyncio.create_task(
        asyncio.to_thread(input, "\ncommand> ")
    )
    try:
        while True:
            if end_session_event.is_set():
                print("\n[session end] 사용자 요청으로 세션 종료.")
                # 작별 인사 오디오가 끝날 때까지 대기 (최대 5초)
                deadline = time.monotonic() + 5.0
                while audio_io.get_buffered_output_duration() > 0 and time.monotonic() < deadline:
                    await asyncio.sleep(0.1)
                exit_reason = "sleep"
                break

            if time.monotonic() - last_activity_at >= idle_timeout_seconds:
                if audio_io.get_buffered_output_duration() > 0:
                    last_activity_at = time.monotonic()
                else:
                    print("\n[idle timeout] Returning to wakeword standby mode.")
                    exit_reason = "sleep"
                    break

            try:
                line = await asyncio.wait_for(asyncio.shield(input_task), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            except EOFError:
                print("\nInput stream closed. Exiting.")
                exit_reason = "exit"
                break

            input_task = asyncio.create_task(asyncio.to_thread(input, "\ncommand> "))
            line = line.strip()
            if not line:
                continue
            if line == "/exit":
                exit_reason = "exit"
                break
    finally:
        input_task.cancel()
        receiver_task.cancel()
        uplink_task.cancel()
        # 태스크 취소 전에 오디오 스트림을 먼저 중단해 입력 큐 오버플로우를 방지한다.
        await audio_io.stop()
        await asyncio.gather(receiver_task, uplink_task, return_exceptions=True)
        await client.close()
        combined = "\n".join(session_transcripts)
        if combined and memory_server_client is not None and memory_server_client.enabled:
            try:
                await asyncio.shield(memory_server_client.ingest_text(combined))
                print(f"[memory] {len(session_transcripts)}개 발화 저장 완료")
            except Exception as exc:
                print(f"[memory] 세션 저장 실패: {exc}")

    return exit_reason, combined if session_transcripts else ""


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
    "이제 그만", "그만할게", "그만 할게", "들어가 볼게", "들어갈게",
    "잘게", "자야겠다", "꺼줘", "종료해줘", "끊을게", "이만 할게",
    "이만할게", "나 갈게", "가볼게", "그만하자",
)


def _is_farewell(transcript: str) -> bool:
    return any(kw in transcript for kw in _FAREWELL_KEYWORDS)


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
