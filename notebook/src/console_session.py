from __future__ import annotations

import asyncio
import base64
import json
import time
from collections.abc import Callable
from typing import Any, Literal
from uuid import uuid4

from audio.sounddevice_io import SoundDeviceAudioIO
from memory_server_client import MemoryServerClient
from realtime_client import LANGUAGE_SCOPES, RealtimeClient
from session_prompt import RESPONSE_LANGUAGES
from spoken_response import prepare_spoken_tts_text, split_spoken_tts_text, spoken_language
from tts_client import CosyVoiceTTSClient, TTSModelMismatchError
from console_input import poll_console_command
from ui_bridge import KioskBridge
from gesture_input import GestureInput
import tools as local_tools


SessionExitReason = Literal["sleep", "exit", "switch", "error"]
_TTS_ERROR_NOTICE = "음성을 재생하지 못했습니다. 음성 서버 연결을 확인해 주세요."
_TTS_MODEL_ERROR_NOTICE = "선택한 음성 모델과 서버 응답이 다릅니다. 합성을 중단했으니 서버 설정을 확인해 주세요."
_LANGUAGE_TIMEOUT = 8.0


class _LanguageSync:
    """One session.update in flight. The receive loop must stay free to read its ACK."""

    def __init__(self, client, control):
        self.client = client
        self.control = control
        self.pending = None
        self.deadline = 0.0
        self.receipt = None
        self.seen_calls = set()
        self.seen_inputs = set()
        self.may_change = False

    def user_turn(self, item_id=None):
        # A follow-up can contain a fresh call_id after a failed write. Only a
        # new user input authorizes another attempt with the refreshed version.
        if item_id:
            if item_id in self.seen_inputs:
                return
            self.seen_inputs.add(item_id)
        self.may_change = True

    async def tool(self, call, *, valid_response):
        call_id = call.get("call_id")
        if not isinstance(call_id, str) or not call_id or call_id in self.seen_calls:
            return None
        self.seen_calls.add(call_id)
        if not self.may_change:
            return {"ok": False, "error": "new_user_request_required"}
        self.may_change = False
        try:
            # Reject repeated keys rather than letting a second scope override the first.
            pairs = json.loads(call.get("arguments", ""), object_pairs_hook=lambda pairs: pairs)
            args = dict(pairs)
            valid = (call["arguments"].lstrip().startswith("{") and len(pairs) == 2
                     and set(args) == {"language", "scope"}
                     and isinstance(args["language"], str) and args["language"] in RESPONSE_LANGUAGES
                     and args["scope"] in LANGUAGE_SCOPES)
        except (KeyError, ValueError, TypeError, AttributeError):
            valid = False
        if not valid_response or not valid or call.get("status", "completed") != "completed":
            return {"ok": False, "error": "invalid"}
        try:
            result = await self.control.request(args["language"], args["scope"])
        except Exception:
            return {"ok": False, "error": "failed"}
        if result.get("ok") is True and args["scope"] != "next_session":
            self.receipt = (call_id, result)
            return None  # Send the success receipt only after the matching acknowledgement.
        return result

    async def ready(self):
        if self.pending is not None:
            return False
        code = self.control.desired
        self.control.changed.clear()
        if code == self.control.language and self.receipt is None:
            return True
        instructions = self.client.instructions_for_language(code)
        event_id = uuid4().hex
        self.pending = (event_id, code, instructions)
        self.deadline = time.monotonic() + _LANGUAGE_TIMEOUT
        await self.client.send_event({
            "type": "session.update", "event_id": event_id,
            "session": {"type": "realtime", "instructions": instructions},
        })
        return False

    async def acknowledge(self, event):
        if self.pending is None:
            return False
        event_id, code, instructions = self.pending
        if event.get("type") == "error" and (event.get("error") or {}).get("event_id") == event_id:
            self.deadline = 0.0
            return False
        if (event.get("type") != "session.updated" or time.monotonic() >= self.deadline
                or (event.get("session") or {}).get("instructions") != instructions):
            return False
        self.control.confirm(code)
        if self.receipt is not None:
            call_id, result = self.receipt
            self.receipt = None
            if result["language"] != code or self.control.desired != code:
                result = {"ok": False, "error": "conflict"}
            await self.client.send_event({
                "type": "conversation.item.create",
                "item": {"type": "function_call_output", "call_id": call_id,
                         "output": json.dumps(result, ensure_ascii=False)},
            })
        self.pending = None
        return True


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
    response_latency=None,
    response_language=None,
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
    # The desktop UI already displays speech. Keep queries and quoted web data out of stdout.
    def print_transcript(*args, **kwargs):
        if ui is None:
            print(*args, **kwargs)

    print_transcript("User transcripts and assistant transcripts will be printed here.")
    if tts_client is None:
        print("Assistant audio will play directly from the Realtime API.")
    else:
        print("Realtime text responses will play through the external TTS server.")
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
    deferred_response = False
    playback_epoch = 0
    speech_started_at = time.monotonic()
    notification_task = None
    notification_playback_started = False
    notification_preempted = False
    from proactive.opener import ReminderOpener
    language_sync = _LanguageSync(client, response_language) if response_language is not None else None
    opener_options = ({"response_language": response_language.language} if language_sync else {})
    reminder_opener = ReminderOpener(client, **opener_options) if notification is not None else None
    answer_language = response_language.language if language_sync else "ko"
    response_requested = False
    handling_tools = False
    microphone_not_before = 0.0  # AudioChunk uses wall time, unlike playback timers.
    deferred_latency_turn = None
    if response_latency is not None:
        audio_io.set_playback_callback(response_latency.played)

    async def request_response(turn=None) -> None:
        nonlocal deferred_response, deferred_latency_turn, response_requested
        if (active_response_id in interrupted_responses or
                (language_sync and (handling_tools or response_requested or active_response_id
                                    or not await language_sync.ready()))):
            deferred_response = True
            deferred_latency_turn = turn
        else:
            deferred_response = False
            response_requested = True
            kwargs = ({'metadata': response_latency.metadata(turn)}
                      if response_latency is not None else {})
            if response_latency is not None:
                kwargs['event_id'] = kwargs['metadata']['mindmate_latency']
            await client.create_response(**kwargs)

    def record_assistant(text: str, response_id: str | None) -> None:
        turn = {"role": "assistant", "text": text}
        session_turns.append(turn)
        if response_id:
            response_turns.setdefault(response_id, []).append(turn)

    def set_phase(value: str) -> None:
        nonlocal phase
        phase = value
        refresh_display()

    def refresh_display() -> None:
        if response_latency is not None:
            response_latency.settle(busy=bool(active_response_id) or tts_is_active()
                                    or audio_io.get_buffered_output_duration() > 0
                                    or audio_io.has_pending_playback_callback())
        if ui is not None:
            # Playback can continue after response.done / the last TTS chunk.
            mode = "speaking" if audio_io.get_buffered_output_duration() > 0 else phase
            if mode == "listening" and tts_is_active():
                mode = "thinking"
            ui.update(mode=mode)

    def tts_is_active() -> bool:
        return any(not task.done() and not task.cancelling() for task in tts_tasks)

    def should_block_microphone() -> bool:
        if barge_in_enabled:
            return False
        # Preparing an unsolicited question must leave the first user utterance
        # audible. Ordinary synthesis and actual speaker output retain echo gates.
        ordinary_tts = any(task is not notification_task and not task.done() and not task.cancelling()
                           for task in tts_tasks)
        return (ordinary_tts or audio_io.get_buffered_output_duration() > 0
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
        if not text or should_ignore_transcript(text):
            return
        await yield_notification_to_user(explicit_text=True)
        set_phase('thinking')
        last_user_text = response_requested_for_transcript = text
        last_activity_at = time.monotonic()
        session_turns.append({'role':'user','text':text})
        if language_sync:
            language_sync.user_turn()
        print_transcript(f'\nuser> {text}')
        await client.send_event({'type':'conversation.item.create','item':{
            'type':'message','role':'user','content':[{'type':'input_text','text':text}]}})
        await request_response()

    async def play_tts(text: str, epoch: int, response_id: str | None, language: str) -> None:
        nonlocal assistant_block_until
        nonlocal last_activity_at

        if tts_client is None:
            return

        try:
            async with tts_stream_lock:
                print("[tts] synthesizing...", flush=True)
                # Keep every chunk of this utterance on one model, even after a UI switch.
                snapshot = getattr(tts_client, 'for_utterance', None)
                utterance_tts = snapshot() if callable(snapshot) else tts_client
                if language_sync and hasattr(utterance_tts, "with_response_language"):
                    utterance_tts = utterance_tts.with_response_language(language)
                tag = (response_latency.tag(response_id, 'cosyvoice_tts',
                       getattr(utterance_tts, 'tts_model', 'unknown'))
                       if response_latency is not None else None)
                for chunk in split_spoken_tts_text(text, max_chars=tts_max_chars):
                    async for pcm16 in utterance_tts.stream_pcm(chunk, character_id=character_id):
                        if epoch != playback_epoch:
                            return
                        audio_duration = audio_io.queue_output_audio(
                            pcm16, **({'playback_tag': tag} if tag is not None else {}))
                        if ui is not None and ui.state["notice"] in (_TTS_ERROR_NOTICE, _TTS_MODEL_ERROR_NOTICE):
                            ui.update(notice="")
                        refresh_display()
                        now = time.monotonic()
                        last_activity_at = now
                        if not barge_in_enabled:
                            assistant_block_until = max(assistant_block_until, now) + audio_duration
                print("[tts] playback queued", flush=True)
        except asyncio.CancelledError:
            raise
        except TTSModelMismatchError:
            if response_latency is not None:
                response_latency.fail_response(response_id)
            if ui is not None:
                ui.update(notice=_TTS_MODEL_ERROR_NOTICE)
        except Exception as exc:
            if response_latency is not None:
                response_latency.fail_response(response_id)
            print("\n[tts error]", type(exc).__name__)
            if ui is not None:
                ui.update(notice=_TTS_ERROR_NOTICE)
        finally:
            if not barge_in_enabled and epoch == playback_epoch:
                assistant_block_until = max(
                    assistant_block_until,
                    time.monotonic()
                    + audio_io.get_buffered_output_duration()
                    + playback_cooldown_seconds,
                )

    def schedule_tts(text: str, response_id: str | None, language: str) -> None:
        nonlocal speech_started_at
        if not tts_is_active():
            speech_started_at = time.monotonic()
        task = asyncio.create_task(play_tts(text, playback_epoch, response_id, language))
        tts_tasks.add(task)
        task.add_done_callback(tts_tasks.discard)

    def cancel_tts_playback() -> None:
        nonlocal playback_epoch
        playback_epoch += 1
        if response_latency is not None:
            response_latency.invalidate()
        for task in tuple(tts_tasks):
            task.cancel()
        audio_io.clear_output_audio()
        audio_io.reset_output_tracking()

    async def stop_by_gesture() -> None:
        nonlocal assistant_block_until, microphone_not_before, last_activity_at
        nonlocal current_assistant_item_id, current_assistant_content_index
        nonlocal should_end_session, tts_interrupted_by_user
        nonlocal assistant_audio_line_open, assistant_text_line_open
        nonlocal response_requested_for_transcript, last_user_text
        # Invalidate before the first await: late deltas/done must not restart playback.
        stopped_ids = {rid for rid in (output_response_id, active_response_id) if rid}
        interrupted_responses.update(stopped_ids)
        item_id = current_assistant_item_id
        content_index = current_assistant_content_index
        played_ms = audio_io.get_played_output_duration_ms()
        cancel_tts_playback()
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
        nonlocal active_response_id, output_response_id, deferred_response, speech_started_at
        nonlocal answer_language, response_requested, handling_tools

        event_type = str(event.get("type", ""))
        received_at = time.monotonic()
        if language_sync and await language_sync.acknowledge(event):
            if deferred_response:
                await request_response(deferred_latency_turn)
            return
        if reminder_opener is not None and await reminder_opener.handle(event):
            return
        # With interruption disabled, protect only actual speaker output from
        # echo. During preparation the user's first utterance takes precedence.
        if (not barge_in_enabled and notification_task is not None
                and not notification_task.done() and not notification_task.cancelling()
                and notification_playback_started and audio_io.get_buffered_output_duration() > 0
                and event_type in {'input_audio_buffer.speech_started',
                                   'input_audio_buffer.speech_stopped',
                                   'conversation.item.input_audio_transcription.completed'}):
            return
        response_id = event.get("response_id") or event.get("response", {}).get("id")
        if response_id in interrupted_responses:
            if event_type == "response.done" and active_response_id == response_id:
                active_response_id = None
                if deferred_response:
                    deferred_response = False
                    await request_response(deferred_latency_turn)
            return

        if event_type in {"session.created", "session.updated"}:
            return

        if event_type == "response.created":
            response_requested = False
            if language_sync:
                answer_language = response_language.language
            if response_latency is not None:
                response_latency.created(response_id, event.get('response', {}).get('metadata'))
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
            if response_latency is not None:
                response_latency.speech_started(event.get('item_id'))
            set_phase("listening")
            print("\n[user speech detected]")
            return

        if event_type == "input_audio_buffer.speech_stopped":
            if response_latency is not None:
                response_latency.speech_stopped(event.get('item_id'), at=received_at)
            set_phase("thinking")
            return

        if event_type == "conversation.item.input_audio_transcription.completed":
            latency_turn = (response_latency.transcript_turn(event.get('item_id'))
                            if response_latency is not None else None)
            transcript = str(event.get("transcript", "")).strip()
            if should_ignore_transcript(transcript):
                if latency_turn is not None:
                    response_latency.invalidate('ignored')
                last_user_text = ""
                response_requested_for_transcript = ""
                print_transcript(f"\n[ignored transcript] {transcript}")
                set_phase("listening")
                return

            if transcript:
                await yield_notification_to_user()

            if transcript and transcript != last_user_text:
                last_user_text = transcript
                last_activity_at = time.monotonic()
                print_transcript(f"\nuser> {transcript}")
                if tts_interrupted_by_user and _is_interrupt_only(transcript):
                    if latency_turn is not None:
                        response_latency.invalidate('ignored')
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
                if language_sync:
                    language_sync.user_turn(event.get("item_id"))
                set_phase("thinking")
                await request_response(latency_turn)
                response_requested_for_transcript = transcript
            return

        if event_type == "conversation.item.input_audio_transcription.failed":
            if response_latency is not None and response_latency.transcript_turn(event.get('item_id')):
                response_latency.invalidate('error')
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
                tag = (response_latency.tag(response_id, 'realtime_audio', response_latency.model)
                       if response_latency is not None else None)
                audio_duration = audio_io.queue_output_audio(base64.b64decode(delta),
                    **({'playback_tag': tag} if tag is not None else {}))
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
            response_requested = False
            if active_response_id == response_id:
                active_response_id = None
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
            if response_id:
                response_items[response_id] = {item["id"] for item in outputs
                                               if item.get("type") == "message" and item.get("id")}
            function_calls = [item for item in outputs if item.get("type") == "function_call"]
            if response_latency is not None:
                response_latency.response_done(response_id, continuing=bool(function_calls),
                    failed=event.get('response', {}).get('status') in ('cancelled', 'failed', 'incomplete'))
            if function_calls:
                handling_tools = True
                language_calls = [fc for fc in function_calls if fc.get("name") == "set_response_language"]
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
                    if tool_name == "set_response_language" and language_sync:
                        result = await language_sync.tool(
                            fc, valid_response=(len(language_calls) == 1
                                                and event["response"].get("status") == "completed"))
                        if result is None:
                            continue
                    else:
                        try:
                            arguments = json.loads(fc.get("arguments", "{}"))
                        except (ValueError, TypeError, RecursionError):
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
                handling_tools = False
                if web_skipped == len(function_calls):
                    set_phase("listening")
                elif should_create_followup_response:
                    await request_response(response_latency.response_turn(response_id)
                                           if response_latency is not None else None)
            else:
                for text in pending_response_texts:
                    record_assistant(text, response_id)
                    if tts_client is not None:
                        output_response_id = response_id
                        language = spoken_language(text, answer_language) if language_sync else "ko"
                        spoken_text = prepare_spoken_tts_text(text, response_language=language)
                        if spoken_text != text:
                            print(
                                f"[tts] 음성용 응답을 {len(text)}자에서 "
                                f"{len(spoken_text)}자로 정리했습니다."
                            )
                        schedule_tts(spoken_text, response_id, language)
                pending_response_texts = []
                set_phase("listening")
                if should_end_session:
                    # The tool follow-up contains the farewell. Queue it before
                    # asking the main loop to close after playback has drained.
                    end_session_event.set()
                elif language_sync and deferred_response:
                    await request_response(deferred_latency_turn)
            return

        if event_type == "error":
            response_requested = False
            if response_latency is not None:
                response_latency.fail_response(response_id)
                response_latency.request_failed(event.get('error', {}).get('event_id'))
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
                # This is assistant speech, never a fabricated user request.
                await client.send_event({'type':'conversation.item.create','item':{
                    'type':'message','role':'assistant','content':[{'type':'text','text':text}]}})
                session_turns.append({'role':'assistant','text':text})
                if ui is not None:
                    ui.update(proactive_text=text)

            async def notification_runner():
                nonlocal assistant_block_until, microphone_not_before
                try:
                    if ui is not None:
                        ui.update(proactive='일정 확인 질문 준비 중')
                    await asyncio.sleep(.5)
                    await play_reminder(proactive,notification,tts_client,audio_io,character_id,
                                        notification_started,notification_completed,
                                        make_text=reminder_opener.generate,
                                        should_cancel=lambda: notification_preempted,
                                        **opener_options)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    print('[proactive playback]',type(exc).__name__)
                    if ui is not None:
                        ui.update(notice='먼저 말 걸기 음성을 재생하지 못했어요. 연결을 확인해 주세요.')
                finally:
                    if not barge_in_enabled and notification_playback_started and not notification_preempted:
                        # Drop buffered capture and a short speaker echo tail before listening.
                        assistant_block_until = time.monotonic() + .2
                        microphone_not_before = time.time() + .2
                    if not notification_preempted and phase in {'listening', 'speaking'}:
                        set_phase('listening')

            speech_started_at = time.monotonic()
            notification_task = asyncio.create_task(notification_runner())
            tts_tasks.add(notification_task)
            notification_task.add_done_callback(tts_tasks.discard)
        if initial_text and initial_text.strip():
            await submit_user_text(initial_text)

        while True:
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
            if language_sync:
                if language_sync.pending and time.monotonic() >= language_sync.deadline:
                    # A missing ACK leaves the actual model instructions unknown.
                    # Do not confirm the change or generate a possibly wrong-language reply.
                    if ui is not None:
                        ui.update(notice="답변 언어 적용을 확인하지 못했습니다. 대화를 다시 시작해 주세요.")
                    exit_reason = "error"
                    break
                if (response_language.changed.is_set() and not handling_tools and not response_requested
                        and active_response_id is None and not end_session_event.is_set()
                        and not tts_is_active() and audio_io.get_buffered_output_duration() <= 0):
                    await language_sync.ready()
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
                # Synthesis has its own transport timeout. Fall through to the
                # normal console/control polling while playback is pending;
                # a slow first TTS chunk must not be cut off after 10 seconds.
                if not (tts_is_active() or audio_io.get_buffered_output_duration() > 0):
                    print("\n[session end] 사용자 요청으로 세션 종료.")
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
            if not line.startswith('/'):
                await submit_user_text(line)
    finally:
        if response_latency is not None:
            response_latency.close()
            audio_io.set_playback_callback(None)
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
        "배경 소음",
        "기계음",
        "사용자 발화로 만들지",
    )
    if any(keyword in normalized for keyword in leaked_prompt_keywords):
        return True

    return normalized == "인사" or len(normalized) == 1
