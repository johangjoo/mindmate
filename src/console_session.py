from __future__ import annotations

import asyncio
import base64
import time
from collections.abc import Callable
from typing import Any

from audio.sounddevice_io import SoundDeviceAudioIO
from realtime_client import RealtimeClient


# 사용자 음성 입력과 모델 음성 출력을 연결하는 콘솔 실행 루프입니다.
# 이 파일은 콘솔 로그와 프로그램 수명주기를 담당하고, 실제 API 통신은 realtime_client에 맡깁니다.
async def run_console_session(client: RealtimeClient, audio_io: SoundDeviceAudioIO) -> None:
    print("OpenAI Realtime API에 연결 중입니다...")
    await client.connect()

    audio_io.set_status_callback(lambda message: print(f"\n[오디오 상태] {message}"))
    await audio_io.start()

    print("연결되었습니다. 마이크 입력을 실시간으로 전송합니다.")
    print("사용자 발화 전사와 모델 응답 전사를 콘솔에 출력합니다.")
    print("모델 오디오는 기본 스피커로 재생됩니다.")
    print("/exit 를 입력하면 세션을 종료합니다.")

    last_user_text = ""
    assistant_audio_line_open = False
    assistant_text_line_open = False
    assistant_block_until = 0.0
    playback_cooldown_seconds = 0.6

    # 서버 이벤트 중 현재 콘솔에서 필요한 것만 처리합니다.
    # 사용자 전사, 모델 전사, 모델 텍스트, 모델 오디오, 에러를 화면에 반영합니다.
    async def handle_event(event: dict[str, Any]) -> None:
        nonlocal last_user_text
        nonlocal assistant_audio_line_open
        nonlocal assistant_text_line_open
        nonlocal assistant_block_until

        event_type = str(event.get("type", ""))

        if event_type in {"session.created", "session.updated"}:
            return

        if event_type == "input_audio_buffer.speech_started":
            audio_io.clear_output_audio()
            print("\n[사용자 발화 감지]")
            return

        if event_type == "conversation.item.input_audio_transcription.segment":
            segment_text = str(event.get("text", "")).strip()
            if segment_text and segment_text != last_user_text:
                last_user_text = segment_text
                print(f"\n사용자> {segment_text}")
            return

        if event_type == "conversation.item.input_audio_transcription.completed":
            transcript = str(event.get("transcript", "")).strip()
            if transcript and transcript != last_user_text:
                last_user_text = transcript
                print(f"\n사용자> {transcript}")
            return

        if event_type == "conversation.item.input_audio_transcription.failed":
            print(f"\n[사용자 전사 실패] {event}")
            return

        if event_type == "response.output_audio.delta":
            delta = str(event.get("delta", ""))
            if delta:
                audio_duration = audio_io.queue_output_audio(base64.b64decode(delta))
                now = time.monotonic()
                assistant_block_until = max(assistant_block_until, now) + audio_duration
            return

        if event_type == "response.output_audio_transcript.delta":
            delta = str(event.get("delta", ""))
            if delta:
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
            return

        if event_type == "response.output_text.delta":
            delta = str(event.get("delta", ""))
            if delta:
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
            return

        if event_type == "response.done":
            if assistant_audio_line_open or assistant_text_line_open:
                print("", flush=True)
            assistant_audio_line_open = False
            assistant_text_line_open = False
            assistant_block_until = max(
                assistant_block_until,
                time.monotonic()
                + audio_io.get_buffered_output_duration()
                + playback_cooldown_seconds,
            )
            return

        if event_type == "error":
            print(f"\n[서버 오류] {event}")

    # 수신 루프는 백그라운드에서 돌리고,
    # 업링크 루프는 마이크 입력을 받아 서버로 보내며,
    # 메인 루프는 종료 명령만 처리합니다.
    receiver_task = asyncio.create_task(client.receive_forever(handle_event))
    uplink_task = asyncio.create_task(
        stream_microphone_audio(
            client,
            audio_io,
            should_block_microphone=lambda: time.monotonic() < assistant_block_until,
        )
    )

    try:
        while True:
            try:
                line = await asyncio.to_thread(input, "\ncommand> ")
            except EOFError:
                print("\n입력이 종료되어 세션을 정리합니다.")
                break
            line = line.strip()
            if not line:
                continue
            if line == "/exit":
                break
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
    # 마이크에서 들어오는 PCM16 청크를 계속 Realtime 입력 버퍼로 전송합니다.
    # assistant 음성이 재생 중이면 업로드를 잠시 막아 에코 루프를 줄입니다.
    while True:
        chunk = await audio_io.read_input_chunk()
        if should_block_microphone():
            continue
        await client.send_input_audio(chunk.pcm16)
