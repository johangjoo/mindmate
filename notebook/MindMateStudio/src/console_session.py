from __future__ import annotations

import asyncio
import base64
import json
import time
from collections.abc import Callable
from functools import partial
from typing import Any, Literal

from audio.sounddevice_io import SoundDeviceAudioIO
from memory_server_client import MemoryServerClient
from usage_recorder import UsageRecorder
from realtime_client import RealtimeClient
from spoken_response import prepare_spoken_tts_text, split_spoken_tts_text
from tts_client import CosyVoiceTTSClient, REFERENCE_TTS_MODELS
from console_input import poll_console_command
from ui_bridge import KioskBridge
from gesture_input import GestureInput
import tools as local_tools
from reply_language import LanguageSession, spoken_language, spoken_passages


SessionExitReason = Literal["sleep", "exit", "switch", "error"]
_TTS_ERROR_NOTICE = "음성을 재생하지 못했습니다. 음성 서버 연결을 확인해 주세요."


async def _speech_pcm(voice, text, character_id, *, ease_ending=False, buffered=None, check=None):
    """Keep a short final window for Qwen, without fading internal HTTP blocks."""
    stream = voice.stream_pcm(text, character_id=character_id)
    if not str(getattr(voice, "tts_model", "")).startswith("qwen-"):
        async for block in stream:
            if check is not None:
                check["received_bytes"] += len(block)
            yield block
        return
    # Some completed Qwen responses end on a voiced sample. Taper only the
    # final 12 ms to zero and preserve every sample, including a short last read.
    rate = voice.expected_sample_rate
    tail_size = 2 * int(rate * .012)
    ease_ending = ease_ending and voice.tts_model == "qwen-1.7b" and rate == 24000
    received = 0
    tail = b""
    iterator = aiter(stream)
    while True:
        try:
            if ease_ending and buffered is not None and len(tail) > tail_size + 1:
                # If a network read stalls, release the reserve while there is
                # still time to play it. Never cancel or start a second read.
                read = asyncio.ensure_future(anext(iterator))
                try:
                    done, _ = await asyncio.wait({read}, timeout=max(0., buffered() - .16))
                    if not done:
                        size = (len(tail) - tail_size) // 2 * 2
                        yield tail[:size]
                        tail = tail[size:]
                    block = await read
                finally:
                    if not read.done():
                        read.cancel()
                        await asyncio.gather(read, return_exceptions=True)
            else:
                block = await anext(iterator)
        except StopAsyncIteration:
            break
        except Exception:
            # A failed stream is still an error, but previously received audio
            # should not disappear with the edit window. Cancellation skips this.
            if ease_ending and len(tail) >= 2:
                yield tail[:len(tail) // 2 * 2]
            raise
        if check is not None:
            check["received_bytes"] += len(block)
        data = tail + block
        keep = tail_size
        if ease_ending:
            # Send the first half-second immediately. Grow the editable tail
            # only when synthesis is ahead of playback, never at the expense
            # of the speaker's next block on a slow connection.
            received += len(block)
            reserve = min(int(rate * .42), (received // 2 - rate // 2) // 2)
            if buffered is not None:
                reserve = min(reserve, len(data) // 2 + int((buffered() - .40) * rate))
            keep = max(keep, 2 * reserve)
        boundary = max(0, len(data) - keep) // 2 * 2
        tail = data[boundary:]
        if boundary:
            yield data[:boundary]
    if len(tail) % 2:
        if len(tail) > 1:
            yield tail[:-1]
        raise ValueError("Incomplete PCM16 sample")
    if tail:
        if ease_ending and len(tail) >= rate * .16:
            # The edit is optional. Never lose the held samples if it fails.
            try:
                from audio.voice_ending import ease_voiced_ending
                edited = ease_voiced_ending(tail, rate)
                if len(edited) < len(tail) or len(edited) % 2:
                    raise ValueError("Invalid ending")
                tail = edited
            except Exception:
                if check is not None:
                    check["original_tail"] = True
        final = bytearray(tail[-tail_size:])
        samples = memoryview(final).cast("h")
        span = max(1, len(samples) - 1)
        for i, value in enumerate(samples):
            samples[i] = round(value * (len(samples) - 1 - i) / span)
        yield tail[:-tail_size] + bytes(final)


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
    gesture_input: GestureInput | None = None,
    shared_gesture: bool = False,
    proactive=None,
    notification=None,
    session_control: asyncio.Queue | None = None,
    language_session: LanguageSession | None = None,
    document_scope: dict | None = None,
    playback_guard_seconds: float = 0.6,
    ease_qwen_ending: bool = False,
    alarm_tools=None,
) -> tuple[SessionExitReason, list[dict[str, str]], str | None, str | None]:
    print("Connecting to OpenAI Realtime API...")
    try:
        await client.connect()
        audio_io.set_status_callback(lambda message: print(f"\n[audio] {message}"))
        await audio_io.start()
    except BaseException:
        if language_session:
            language_session.finish()
        try:
            await audio_io.stop()
        finally:
            await client.close()
        raise

    print("Connected. Microphone audio is streaming in real time.")
    # The desktop UI already displays speech. Keep queries and quoted web data out of stdout.
    def print_transcript(*args, **kwargs):
        if ui is None:
            print(*args, **kwargs)

    print_transcript("User transcripts and assistant transcripts will be printed here.")
    if tts_client is None:
        print("Assistant audio will play directly from the Realtime API.")
    else:
        print("Realtime text responses will play through the CosyVoice TTS server.")
    print("Type /sleep to return to wakeword standby mode.")
    print("Type /exit to close the program.")

    last_user_text = ""
    studio = getattr(ui, "studio", False) is True
    studio_event = getattr(ui, "studio_event", None) if studio else None
    audio_caption = ""
    assistant_audio_line_open = False
    assistant_text_line_open = False
    assistant_block_until = 0.0
    playback_end = 0.0
    current_assistant_item_id: str | None = None
    current_assistant_content_index = 0
    response_requested_for_transcript = ""
    last_activity_at = time.monotonic()
    session_turns: list[dict[str, str]] = []
    web_calls: set[str] = set()
    end_session_event = asyncio.Event()
    should_end_session = False
    requested_character_id: str | None = None
    switch_replay_text: str | None = None
    tts_interrupted_by_user = False
    tts_stream_lock = asyncio.Lock()
    tts_tasks: set[asyncio.Task[None]] = set()
    pending_response_texts: list[str] = []
    phase = "listening"
    active_response_id: str | None = None
    output_response_id: str | None = None
    interrupted_responses: set[str] = set()
    response_items: dict[str, set[str]] = {}
    response_turns: dict[str, list[dict[str, str]]] = {}
    deferred_response: dict[str, Any] | None = None
    playback_epoch = 0
    speech_started_at = time.monotonic()
    notification_task = None
    notification_playback_started = False
    notification_preempted = False
    notification_skipped = False
    from proactive.opener import ReminderOpener
    initial_language = language_session.code if language_session else "ko"
    reminder_opener = ReminderOpener(client, initial_language) if notification is not None else None
    def pinned_tts(code):
        if tts_client is not None and language_session:
            return tts_client.with_response_language(code)
        return tts_client
    microphone_not_before = 0.0  # AudioChunk uses wall time, unlike playback timers.

    def document_number(text: str) -> int | None:
        if not document_scope or not document_scope.get("documents"):
            return None
        from document_numbers import requested_question
        wake = ui.state.get("wake_label") if ui is not None else None
        if wake and text.startswith(wake):
            text = text[len(wake):].lstrip(" ,、")
        return requested_question(text)

    def ignore_input(text: str) -> bool:
        if len(text) == 1 and document_number(text) is not None:
            return False
        return should_ignore_transcript(text)

    async def request_response(user_text: str | None = None) -> None:
        nonlocal deferred_response
        epoch = playback_epoch
        if language_session and user_text is not None:
            await language_session.before_turn(client, user_text)
        options = {}
        number = document_number(user_text) if user_text else None
        if number is not None:
            from document_search import numbered_input
            options["document_input"] = await numbered_input(
                document_scope, memory_server_client, number, user_text)
            if epoch != playback_epoch or end_session_event.is_set():
                return
        if active_response_id in interrupted_responses:
            deferred_response = options
        else:
            await client.create_response(**options)

    def record_assistant(text: str, response_id: str | None) -> None:
        turn = {"role": "assistant", "text": text}
        session_turns.append(turn)
        if studio_event and tts_client is None:
            studio_event("assistant", text)
        if response_id:
            response_turns.setdefault(response_id, []).append(turn)

    def set_phase(value: str) -> None:
        nonlocal phase
        phase = value
        refresh_display()

    # Local window only. Keep transient counters, never text, PCM or account data.
    check = None
    check_pending = False
    if (ease_qwen_ending and ui is not None and hasattr(audio_io, "output_counts")
            and getattr(tts_client, "tts_model", "") in ("qwen-1.7b", "voxcpm2")):
        check = dict(received_bytes=0, emitted_bytes=0, requests=0, complete=0,
                     errors=0, interruptions=0, original_tail=False)

    def report_output(state):
        nonlocal check_pending
        if check is None:
            return
        check_pending = state == "queued"
        ui.update(playback_check={**check, **audio_io.output_counts(), "state": state})

    def speaker_busy() -> bool:
        # Use the current device queue, not a sum of chunk durations. A tool
        # response without audio must never close the microphone.
        nonlocal playback_end, microphone_not_before
        pending = audio_io.get_buffered_output_duration()
        if barge_in_enabled:
            return pending > 0
        now = time.monotonic()
        if pending > 0:
            playback_end = now + pending
        elif playback_end > now:
            playback_end = now
        if not playback_end:
            return False
        remaining = playback_end + playback_guard_seconds - now
        if remaining > 0:
            # Drop speaker echo even if an ADC block arrives after the gate opens.
            microphone_not_before = time.time() + remaining
            return True
        playback_end = 0.0
        return False

    def refresh_display() -> None:
        if ui is not None:
            # Playback can continue after response.done / the last TTS chunk.
            busy = speaker_busy()
            if check_pending and not busy and not tts_is_active():
                report_output("drained")
            mode = "speaking" if busy else phase
            if mode == "listening" and tts_is_active():
                mode = "thinking"
            ui.update(mode=mode)

    def tts_is_active() -> bool:
        return any(not task.done() and not task.cancelling() for task in tts_tasks)

    def preparing_studio_reminder() -> bool:
        # Studio opens this session to speak first. Even a VAD start without
        # a transcript would otherwise cancel the draft before the first PCM.
        if notification_skipped:
            return True  # Keep the mic closed until the empty session exits.
        return (studio and notification_task is not None and not notification_playback_started
                and not notification_task.done() and not notification_task.cancelling())

    def should_block_microphone() -> bool:
        if barge_in_enabled:
            return False
        # Other clients keep user priority during preparation. Once queued,
        # speaker_busy covers playback without waiting for the delivery receipt.
        ordinary_tts = any(task is not notification_task and not task.done() and not task.cancelling()
                           for task in tts_tasks)
        return (speaker_busy() or ordinary_tts or preparing_studio_reminder()
                or time.monotonic() < assistant_block_until)

    async def yield_notification_to_user(*, explicit_text: bool = False) -> None:
        nonlocal notification_preempted
        if notification_task is None or notification_task.done() or notification_task.cancelling():
            return
        if notification_playback_started:
            # A finished spoken question can commit its delivery receipt while
            # the user answers. Do not relabel that delivery as interrupted.
            if audio_io.get_buffered_output_duration() <= 0:
                return
            if not barge_in_enabled and not explicit_text:
                return
        # Set before any await: even a late draft/claim result cannot queue audio.
        notification_preempted = True
        pending_draft = (reminder_opener is not None and reminder_opener.future is not None
                         and not reminder_opener.future.done())
        if reminder_opener is not None:
            reminder_opener.closed = True
            if pending_draft:
                # Own the cancellation once. _request's finally must not send
                # a second cancel, or cancel an already completed draft.
                reminder_opener.future.cancel()
        notification_task.cancel()
        if notification_playback_started:
            audio_io.clear_output_audio()
            audio_io.reset_output_tracking()
        if ui is not None:
            ui.update(proactive='사용자 대화 우선')
        if pending_draft:
            await reminder_opener.cancel_response()

    async def submit_user_text(text: str) -> None:
        nonlocal last_user_text, response_requested_for_transcript, last_activity_at
        text = text.strip()
        if not text or ignore_input(text):
            return
        await yield_notification_to_user(explicit_text=True)
        set_phase('thinking')
        last_user_text = response_requested_for_transcript = text
        last_activity_at = time.monotonic()
        session_turns.append({'role':'user','text':text})
        if studio_event:
            studio_event("user", text)
        print_transcript(f'\nuser> {text}')
        await client.send_event({'type':'conversation.item.create','item':{
            'type':'message','role':'user','content':[{'type':'input_text','text':text}]}})
        await request_response(text)

    async def play_tts(chunks, epoch: int, caption: str) -> None:
        nonlocal last_activity_at

        if tts_client is None:
            return

        try:
            async with tts_stream_lock:
                print("[tts] synthesizing...", flush=True)
                for index, (chunk, voice) in enumerate(chunks):
                    if check is not None:
                        check["requests"] += 1
                        report_output("synthesizing")
                    async for pcm16 in _speech_pcm(
                        voice, chunk, character_id,
                        ease_ending=ease_qwen_ending and index == len(chunks) - 1,
                        buffered=audio_io.get_buffered_output_duration,
                        check=check,
                    ):
                        if epoch != playback_epoch:
                            return
                        audio_io.queue_output_audio(pcm16)
                        # Skip drafts, tool preambles and synthesis attempts with no audio.
                        if studio_event and caption and pcm16:
                            studio_event("assistant", caption)
                            caption = ""
                        if check is not None:
                            check["emitted_bytes"] += len(pcm16)
                        if ui is not None and ui.state["notice"] == _TTS_ERROR_NOTICE:
                            ui.update(notice="")
                        refresh_display()
                        last_activity_at = time.monotonic()
                    if check is not None:
                        check["complete"] += 1
                report_output("queued")
                print("[tts] playback queued", flush=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if check is not None:
                check["errors"] += 1
                report_output("tts_error")
            print("\n[tts error]", type(exc).__name__)
            if ui is not None:
                ui.update(notice=_TTS_ERROR_NOTICE)

    def schedule_tts(text: str, code: str) -> None:
        nonlocal speech_started_at
        model = getattr(tts_client, "tts_model", "")
        split_languages = model == "voxcpm2" or (ease_qwen_ending and model == "qwen-1.7b")
        parts = spoken_passages(code, text) if split_languages else [(code, text)]
        chunks = []
        for language, passage in parts:
            spoken = prepare_spoken_tts_text(passage, language)
            if (model in REFERENCE_TTS_MODELS and passage.endswith(".")
                    and spoken and spoken[-1].isalnum()):
                spoken += "."
            voice = pinned_tts(language)
            chunks.extend((chunk, voice) for chunk in split_spoken_tts_text(spoken, max_chars=tts_max_chars)
                          if chunk and chunk != ".")
        if not chunks:
            return
        if not tts_is_active():
            speech_started_at = time.monotonic()
        task = asyncio.create_task(play_tts(chunks, playback_epoch, text))
        tts_tasks.add(task)
        task.add_done_callback(tts_tasks.discard)

    def cancel_tts_playback(reason="interrupted") -> None:
        nonlocal playback_epoch, playback_end
        playback_epoch += 1
        playback_end = 0.0
        interrupted = tts_is_active() or audio_io.get_buffered_output_duration() > 0
        for task in tuple(tts_tasks):
            task.cancel()
        audio_io.clear_output_audio()
        audio_io.reset_output_tracking()
        if check is not None and interrupted:
            check["interruptions"] += 1
            report_output(reason)

    async def stop_by_gesture() -> None:
        nonlocal deferred_response
        nonlocal assistant_block_until, microphone_not_before, last_activity_at
        nonlocal current_assistant_item_id, current_assistant_content_index
        nonlocal should_end_session, tts_interrupted_by_user
        nonlocal assistant_audio_line_open, assistant_text_line_open
        nonlocal response_requested_for_transcript, last_user_text
        # Invalidate before the first await: late deltas/done must not restart playback.
        stopped_ids = {rid for rid in (output_response_id, active_response_id) if rid}
        interrupted_responses.update(stopped_ids)
        deferred_response = None
        item_id = current_assistant_item_id
        content_index = current_assistant_content_index
        played_ms = audio_io.get_played_output_duration_ms()
        cancel_tts_playback("stop")
        pending_response_texts.clear()
        current_assistant_item_id = None
        current_assistant_content_index = 0
        assistant_audio_line_open = assistant_text_line_open = False
        response_requested_for_transcript = last_user_text = ""
        should_end_session = False
        end_session_event.clear()
        tts_interrupted_by_user = True
        # Discard the device's last output chunk and a short acoustic echo tail.
        assistant_block_until = time.monotonic() + 0.2
        microphone_not_before = time.time() + 0.2
        last_activity_at = time.monotonic()
        for rid in stopped_ids:
            turns = response_turns.pop(rid, [])
            session_turns[:] = [turn for turn in session_turns
                                if not any(turn is stopped for stopped in turns)]
        set_phase("listening")
        print("\n[gesture STOP] 재생을 멈추고 다음 발화를 기다립니다.")
        if active_response_id:
            await client.send_event({"type": "response.cancel", "response_id": active_response_id})
        if tts_client is None and item_id:
            await client.truncate_conversation_item(item_id, content_index, played_ms)
        elif tts_client is not None:
            # Text-only responses have no audio alignment. Remove the interrupted
            # message conservatively instead of pretending its full text was heard.
            for rid in stopped_ids:
                for message_id in response_items.get(rid, set()):
                    await client.send_event({"type": "conversation.item.delete", "item_id": message_id})

    async def watch_gestures() -> None:
        if gesture_input is None:
            return
        gesture_input.start()
        reported_error = None
        while True:
            if gesture_input.error and gesture_input.error != reported_error:
                reported_error = gesture_input.error
                print(f"\n[gesture unavailable] {reported_error}")
                if ui is not None:
                    ui.update(notice="손동작 감지를 사용할 수 없습니다. 카메라 설정을 확인해 주세요.")
            if ui is not None:
                ui.update(gesture=gesture_input.display_state())
            if gesture_input.take_stop(not_before=speech_started_at):
                speaking = (tts_is_active() or audio_io.get_buffered_output_duration() > 0
                            or (active_response_id is not None and current_assistant_item_id is not None))
                if speaking:
                    await stop_by_gesture()
            await asyncio.sleep(0.05)

    async def handle_event(event: dict[str, Any]) -> None:
        nonlocal last_user_text
        nonlocal audio_caption
        nonlocal assistant_audio_line_open
        nonlocal assistant_text_line_open
        nonlocal last_activity_at
        nonlocal current_assistant_item_id
        nonlocal current_assistant_content_index
        nonlocal response_requested_for_transcript
        nonlocal should_end_session
        nonlocal requested_character_id
        nonlocal switch_replay_text
        nonlocal tts_interrupted_by_user
        nonlocal pending_response_texts
        nonlocal active_response_id, output_response_id, deferred_response, speech_started_at

        event_type = str(event.get("type", ""))
        if reminder_opener is not None and await reminder_opener.handle(event):
            return
        if (not barge_in_enabled and notification_task is not None
                and event_type in {'input_audio_buffer.speech_started',
                                   'input_audio_buffer.speech_stopped',
                                   'conversation.item.input_audio_transcription.completed',
                                   'conversation.item.input_audio_transcription.failed'}):
            if preparing_studio_reminder() or (
                    notification_playback_started and not notification_task.done()
                    and not notification_task.cancelling() and audio_io.get_buffered_output_duration() > 0):
                return
        response_id = event.get("response_id") or event.get("response", {}).get("id")
        if response_id in interrupted_responses:
            if event_type == "response.done" and active_response_id == response_id:
                active_response_id = None
                if deferred_response is not None:
                    options, deferred_response = deferred_response, None
                    await client.create_response(**options)
            return

        if event_type in {"session.created", "session.updated"}:
            return

        if event_type == "response.created":
            active_response_id = response_id
            pending_response_texts = []
            set_phase("thinking")
            return

        if event_type == "input_audio_buffer.speech_started":
            await yield_notification_to_user()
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
            if ignore_input(transcript):
                last_user_text = ""
                response_requested_for_transcript = ""
                print_transcript(f"\n[ignored transcript] {transcript}")
                set_phase("listening")
                return

            if transcript:
                await yield_notification_to_user()
                if studio_event:
                    studio_event("user", transcript)

            repeat_question = (transcript == last_user_text and not response_requested_for_transcript
                               and document_number(transcript) is not None)
            if transcript and (transcript != last_user_text or repeat_question):
                last_user_text = transcript
                last_activity_at = time.monotonic()
                print_transcript(f"\nuser> {transcript}")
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
                response_requested_for_transcript = transcript
                await request_response(transcript)
            return

        if event_type == "conversation.item.input_audio_transcription.failed":
            print("\n[user transcription failed]")
            set_phase("listening")
            return

        if event_type == "response.output_audio.delta":
            delta = str(event.get("delta", ""))
            if delta:
                item_id = str(event.get("item_id", "")).strip() or None
                content_index = int(event.get("content_index", 0))
                if item_id and item_id != current_assistant_item_id:
                    speech_started_at = time.monotonic()
                    current_assistant_item_id = item_id
                    current_assistant_content_index = content_index
                    audio_io.reset_output_tracking()
                output_response_id = response_id
                audio_io.queue_output_audio(base64.b64decode(delta))
                refresh_display()
                last_activity_at = time.monotonic()
                return

        if event_type == "response.output_audio_transcript.delta":
            delta = str(event.get("delta", ""))
            if delta:
                last_activity_at = time.monotonic()
                if studio_event and tts_client is None:
                    audio_caption = (audio_caption if assistant_audio_line_open else "") + delta
                    studio_event("assistant", audio_caption)
                if not assistant_audio_line_open:
                    print_transcript("\nassistant> ", end="", flush=True)
                    assistant_audio_line_open = True
                print_transcript(delta, end="", flush=True)
            return

        if event_type == "response.output_audio_transcript.done":
            transcript = str(event.get("transcript", "")).strip()
            if transcript and not assistant_audio_line_open:
                print_transcript(f"\nassistant> {transcript}")
            elif assistant_audio_line_open:
                print("", flush=True)
            if transcript:
                record_assistant(transcript, response_id)
            assistant_audio_line_open = False
            last_activity_at = time.monotonic()
            return

        if event_type == "response.output_text.delta":
            delta = str(event.get("delta", ""))
            if delta:
                last_activity_at = time.monotonic()
                if not assistant_text_line_open and not assistant_audio_line_open:
                    print_transcript("\nassistant> ", end="", flush=True)
                    assistant_text_line_open = True
                print_transcript(delta, end="", flush=True)
            return

        if event_type == "response.output_text.done":
            text = str(event.get("text", "")).strip()
            if text and not assistant_text_line_open and not assistant_audio_line_open:
                print_transcript(f"\nassistant> {text}")
            elif assistant_text_line_open:
                print("", flush=True)
            if text:
                pending_response_texts.append(text)
            assistant_text_line_open = False
            last_activity_at = time.monotonic()
            return

        if event_type == "response.done":
            if active_response_id == response_id:
                active_response_id = None
            if assistant_audio_line_open or assistant_text_line_open:
                print("", flush=True)
            assistant_audio_line_open = False
            assistant_text_line_open = False
            response_requested_for_transcript = ""
            last_activity_at = time.monotonic()

            # tool call 처리: response 안에 function_call 항목이 있으면 실행하고 결과를 돌려준다.
            outputs: list[dict[str, Any]] = event.get("response", {}).get("output", [])
            if ease_qwen_ending and tts_client is not None:
                # A text part may be final even when the response itself was
                # cancelled. Only speak a complete assistant message, once.
                status = event.get("response", {}).get("status", "completed")
                messages = [m for m in outputs if m.get("type") == "message"
                            and m.get("role", "assistant") == "assistant"]
                if status != "completed" or any(m.get("status", "completed") != "completed" for m in messages):
                    pending_response_texts = []
                    if check is not None:
                        check["errors"] += 1
                        report_output("response_incomplete")
                    if ui is not None and status != "cancelled":
                        ui.update(notice="답변이 끝까지 생성되지 않았습니다. 다시 말씀해 주세요.")
                    set_phase("listening")
                    return
                final_texts = [
                    "".join(part["text"] for part in msg.get("content", [])
                            if part.get("type") in ("output_text", "text")
                            and isinstance(part.get("text"), str)).strip()
                    for msg in messages
                ]
                if final_texts and all(final_texts):
                    pending_response_texts = final_texts
            if response_id:
                response_items[response_id] = {item["id"] for item in outputs
                                               if item.get("type") == "message" and item.get("id")}
            function_calls = [item for item in outputs if item.get("type") == "function_call"]
            if function_calls:
                if pending_response_texts:
                    print("[voice] 도구 호출 전 안내 문구는 재생하지 않습니다.")
                pending_response_texts = []
                set_phase("thinking")
                should_create_followup_response = True
                web_skipped = 0
                for fc in function_calls:
                    tool_name = str(fc.get("name", ""))
                    call_id = str(fc.get("call_id", ""))
                    if tool_name == "search_web":
                        if (not isinstance(fc.get("call_id"), str) or not call_id or call_id in web_calls
                                or event["response"].get("status") != "completed"
                                or fc.get("status", "completed") != "completed"):
                            web_skipped += 1
                            continue
                        web_calls.add(call_id)
                    try:
                        arguments = json.loads(fc.get("arguments", "{}"))
                    except (ValueError, TypeError, RecursionError):
                        arguments = {}
                    if tool_name == "set_response_language" and language_session:
                        if event["response"].get("status") == "completed" and call_id and fc.get("status", "completed") == "completed":
                            result = await language_session.change(client, arguments)
                        else:
                            result = {"ok": False, "error": "Incomplete language change"}
                    elif alarm_tools is not None and tool_name in ("get_current_time", "list_tasks"):
                        result = alarm_tools(tool_name, arguments)
                    elif document_scope:
                        from document_search import dispatch
                        result = await dispatch(document_scope, memory_server_client, tool_name,
                                                arguments, local_tools.execute)
                    else:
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
                if web_skipped == len(function_calls):
                    set_phase("listening")
                elif should_create_followup_response:
                    await request_response()
            else:
                for text in pending_response_texts:
                    record_assistant(text, response_id)
                    if tts_client is not None:
                        output_response_id = response_id
                        code = spoken_language(language_session.code, text) if language_session else "ko"
                        schedule_tts(text, code)
                pending_response_texts = []
                set_phase("listening")
                if should_end_session:
                    # The tool follow-up contains the farewell. Queue it before
                    # asking the main loop to close after playback has drained.
                    end_session_event.set()
            return

        if event_type == "error":
            print("\n[server error]")
            if ui is not None:
                ui.update(notice="음성 응답에 오류가 발생했습니다. 다시 말씀해 주세요.")
            set_phase("listening")

    receiver_task = asyncio.create_task(client.receive_forever(handle_event))
    uplink_task = asyncio.create_task(
        stream_microphone_audio(
            client,
            audio_io,
            should_block_microphone=should_block_microphone,
            not_before=lambda: microphone_not_before,
        )
    )
    gesture_task = asyncio.create_task(watch_gestures()) if gesture_input is not None else None

    exit_reason: SessionExitReason = "sleep"
    usage = UsageRecorder(memory_server_client, character_id) if memory_server_client is not None and memory_server_client.enabled else None
    if usage is not None:
        usage.start()
    try:
        if notification is not None and proactive is not None and not (initial_text and initial_text.strip()):
            from proactive.playback import play_reminder

            def notification_started():
                nonlocal speech_started_at, last_activity_at, notification_playback_started
                notification_playback_started = True
                speech_started_at = last_activity_at = time.monotonic()
                set_phase('speaking')
                if ui is not None:
                    ui.update(proactive='먼저 말 걸기 · 음성 재생 중')

            async def notification_completed(text):
                nonlocal last_activity_at
                last_activity_at = time.monotonic()
                # Realtime accepts assistant history as output_text. The
                # out-of-band draft is added only after confirmed playback.
                await client.send_event({'type':'conversation.item.create','item':{
                    'type':'message','role':'assistant','content':[{'type':'output_text','text':text}]}})
                session_turns.append({'role':'assistant','text':text})
                if ui is not None:
                    ui.update(proactive_text=text)

            async def notification_runner():
                nonlocal assistant_block_until, microphone_not_before, notification_skipped
                try:
                    if ui is not None:
                        ui.update(proactive='일정 확인 질문 준비 중')
                    await asyncio.sleep(.5)
                    voice = pinned_tts(initial_language)
                    # Reminders are fully buffered before claiming the task.
                    # Keep the same Qwen ending as ordinary replies, without
                    # using the (still empty) device queue to size the tail.
                    stream_pcm = None
                    if ease_qwen_ending and getattr(voice, "tts_model", "") == "qwen-1.7b":
                        stream_pcm = partial(_speech_pcm, voice, ease_ending=True)
                    hold = await play_reminder(
                        proactive, notification, voice, audio_io, character_id,
                        notification_started, notification_completed, stream_pcm=stream_pcm,
                        make_text=reminder_opener.generate,
                        make_audio=reminder_opener.generate_audio if tts_client is None else None,
                        on_caption=(lambda text: studio_event("assistant", text)) if studio_event else None,
                        should_cancel=lambda: notification_preempted)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    print('[proactive playback]',type(exc).__name__)
                    hold = '알림 준비 실패'
                    if ui is not None and (not studio or barge_in_enabled or notification_playback_started):
                        ui.update(notice='먼저 말 걸기 음성을 재생하지 못했어요. 연결을 확인해 주세요.')
                finally:
                    if studio and not barge_in_enabled and not notification_playback_started:
                        # Validation, synthesis or STOP can end preparation without
                        # playing audio. Discard late ADC blocks from that interval.
                        microphone_not_before = max(microphone_not_before, time.time())
                    elif not barge_in_enabled and notification_playback_started and not notification_preempted:
                        # Drop buffered capture and a short speaker echo tail before listening.
                        assistant_block_until = time.monotonic() + .2
                        microphone_not_before = time.time() + .2
                # A rejected automatic opening has no question to answer. STOP
                # and explicit user preemption cancel this coroutine instead.
                if (studio and not barge_in_enabled and not notification_playback_started
                        and not notification_preempted and not session_turns):
                    notification_skipped = True
                    reason = hold or getattr(proactive, 'validation_reason', None) or '조건 변경'
                    ui.update(notice=f'알림 보류 · {reason}')
                elif not notification_preempted and phase in {'listening', 'speaking'}:
                    set_phase('listening')

            speech_started_at = time.monotonic()
            notification_task = asyncio.create_task(notification_runner())
            tts_tasks.add(notification_task)
            notification_task.add_done_callback(tts_tasks.discard)
        if initial_text and initial_text.strip():
            await submit_user_text(initial_text)

        while True:
            if notification_skipped:
                break
            refresh_display()
            if session_control is not None and not session_control.empty():
                if session_control.get_nowait() == 'sleep':
                    cancel_tts_playback()
                    exit_reason = 'sleep'
                    break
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
            for task in (receiver_task, uplink_task, *([gesture_task] if gesture_task else [])):
                if task.done():
                    error = task.exception() if not task.cancelled() else None
                    print("\n[voice connection ended]")
                    if ui is not None:
                        ui.update(mode="error", notice="음성 연결이 끊겼습니다. 호출어로 다시 시작해 주세요.")
                    exit_reason = "error"
                    break
            if exit_reason == "error":
                break
            # Keep explicit STOP responsive while a spoken farewell or a
            # model-requested switch waits for the actual speaker to drain.
            if end_session_event.is_set() and not tts_is_active() and not speaker_busy():
                exit_reason = "switch" if requested_character_id else "sleep"
                break

            if time.monotonic() - last_activity_at >= idle_timeout_seconds:
                if phase == "thinking" or tts_is_active() or speaker_busy():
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
            if not line.startswith('/'):
                await submit_user_text(line)
    except asyncio.CancelledError:
        if usage is not None:
            usage.finish('cancelled')
        raise
    except BaseException:
        exit_reason = 'error'
        raise
    finally:
        if language_session:
            language_session.finish()
        if usage is not None:
            usage.finish(exit_reason)
        if gesture_task is not None:
            gesture_task.cancel()
            await asyncio.gather(gesture_task, return_exceptions=True)
            if not shared_gesture:
                try:
                    await asyncio.to_thread(gesture_input.close)
                except Exception as exc:
                    print(f"\n[gesture cleanup] {exc}")
            if ui is not None:
                ui.update(gesture='off', gesture_test=False)
        receiver_task.cancel()
        uplink_task.cancel()
        for task in tuple(tts_tasks):
            task.cancel()
        await asyncio.gather(*tts_tasks, return_exceptions=True)
        # 태스크 취소 전에 오디오 스트림을 먼저 중단해 입력 큐 오버플로우를 방지한다.
        try:
            await audio_io.stop()
        finally:
            if check is not None and check["requests"]:
                report_output("session_" + exit_reason)
            await asyncio.gather(receiver_task, uplink_task, return_exceptions=True)
            try:
                await client.close()
            finally:
                if usage is not None:
                    await usage.close()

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
    not_before: Callable[[], float] = lambda: 0.0,
) -> None:
    while True:
        chunk = await audio_io.read_input_chunk()
        if should_block_microphone() or chunk.captured_at < not_before():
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

    return len(normalized) == 1 and normalized not in {"응", "네", "왜", "예", "好", "对", "是", "不", "嗯"}
