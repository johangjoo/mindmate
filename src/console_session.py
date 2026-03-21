from __future__ import annotations

import asyncio
import base64
import time
from collections.abc import Callable
from typing import Any, Literal

from audio.sounddevice_io import SoundDeviceAudioIO
from realtime_client import RealtimeClient


SessionExitReason = Literal["sleep", "exit"]


async def run_console_session(
    client: RealtimeClient,
    audio_io: SoundDeviceAudioIO,
    idle_timeout_seconds: int,
    barge_in_enabled: bool,
) -> SessionExitReason:
    print("OpenAI Realtime API에 연결 중입니다...")
    await client.connect()

    audio_io.set_status_callback(lambda message: print(f"\n[오디오 상태] {message}"))
    await audio_io.start()

    print("연결되었습니다. 마이크 입력을 실시간으로 전송합니다.")
    print("사용자 발화 전사와 모델 응답 전사를 콘솔에 출력합니다.")
    print("모델 오디오는 기본 스피커로 재생됩니다.")
    print("/sleep 를 입력하면 다시 대기 모드로 돌아갑니다.")
    print("/exit 를 입력하면 프로그램을 종료합니다.")

    last_user_text = ""
    assistant_audio_line_open = False
    assistant_text_line_open = False
    assistant_block_until = 0.0
    playback_cooldown_seconds = 0.6
    current_assistant_item_id: str | None = None
    current_assistant_content_index = 0
    response_requested_for_transcript = ""
    last_activity_at = time.monotonic()

    async def handle_event(event: dict[str, Any]) -> None:
        nonlocal last_user_text
        nonlocal assistant_audio_line_open
        nonlocal assistant_text_line_open
        nonlocal assistant_block_until
        nonlocal last_activity_at
        nonlocal current_assistant_item_id
        nonlocal current_assistant_content_index
        nonlocal response_requested_for_transcript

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
            print("\n[사용자 발화 감지]")
            return

        if event_type == "conversation.item.input_audio_transcription.completed":
            transcript = str(event.get("transcript", "")).strip()
            if should_ignore_transcript(transcript):
                last_user_text = ""
                response_requested_for_transcript = ""
                print(f"\n[무시된 전사] {transcript}")
                return

            if transcript and transcript != last_user_text:
                last_user_text = transcript
                last_activity_at = time.monotonic()
                print(f"\n사용자> {transcript}")
            if transcript and transcript != response_requested_for_transcript:
                await client.create_response()
                response_requested_for_transcript = transcript
            return

        if event_type == "conversation.item.input_audio_transcription.failed":
            print(f"\n[사용자 전사 실패] {event}")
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
            return

        if event_type == "error":
            print(f"\n[서버 오류] {event}")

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

    try:
        while True:
            if time.monotonic() - last_activity_at >= idle_timeout_seconds:
                print("\n[대화 종료] 일정 시간 입력이 없어 대기 모드로 돌아갑니다.")
                return "sleep"

            try:
                line = await asyncio.wait_for(
                    asyncio.to_thread(input, "\ncommand> "),
                    timeout=0.5,
                )
            except asyncio.TimeoutError:
                continue
            except EOFError:
                print("\n입력이 종료되어 프로그램을 정리합니다.")
                return "exit"

            line = line.strip()
            if not line:
                continue
            if line == "/sleep":
                print("\n[대화 종료] 수동으로 대기 모드로 돌아갑니다.")
                return "sleep"
            if line == "/exit":
                return "exit"
    finally:
        receiver_task.cancel()
        uplink_task.cancel()
        await asyncio.gather(receiver_task, uplink_task, return_exceptions=True)
        await audio_io.stop()
        await client.close()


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


def should_ignore_transcript(transcript: str) -> bool:
    normalized = " ".join(transcript.strip().split())
    if not normalized:
        return True

    leaked_prompt_keywords = (
        "한국어 음성",
        "전사하세요",
        "전사하십사오",
        "전사",
        "배경 소음",
        "기계음",
        "사용자 발화로 만들지",
    )
    if any(keyword in normalized for keyword in leaked_prompt_keywords):
        return True

    return len(normalized) == 1
