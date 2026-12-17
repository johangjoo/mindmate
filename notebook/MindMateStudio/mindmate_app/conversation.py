"""Desktop conversation lifecycle using the shared Pi voice/memory clients.

Importing this module opens no devices and makes no requests. The application owns
the camera, language settings and avatar sync; this controller owns microphone
handoff between wakeword listening and one conversation at a time.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from wakeword.phrases import fetch_wake_profile, robot_wake_phrases


async def run_wake_console(detector, label):
    """Send only wake diagnostics to a local console through an anonymous pipe."""
    child = await asyncio.create_subprocess_exec(
        str(Path(sys.executable).with_name("python.exe")), "-I", "-u",
        str(Path(__file__).with_name("wake_console.py")),
        creationflags=subprocess.CREATE_NEW_CONSOLE, stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    previous = None

    def send(value):
        child.stdin.write((json.dumps(value, ensure_ascii=False) + "\n").encode())

    def report(db, text, matched, endpoint, dropped):
        nonlocal previous
        # A paused terminal must never block decoding or accumulate transcripts.
        if child.stdin.is_closing() or child.stdin.transport.get_write_buffer_size() > 8192:
            return
        # Closing the window can break the pipe before wait() completes.
        with suppress(OSError, RuntimeError):
            current = label()
            if current != previous:
                send({"wake": current})
                previous = current
            send([db, text, matched, endpoint, dropped])

    try:
        detector.set_monitor(report)
        code = await child.wait()
        if code not in (0, 0xC000013A):  # Standard Windows close / Ctrl+C.
            raise OSError("Wake console unavailable")
    finally:
        detector.set_monitor(None)
        child.stdin.close()
        if child.returncode is None:
            try:
                await asyncio.wait_for(child.wait(), 1)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    child.terminate()
                await child.wait()


class _SetupError(Exception):
    """A failure already represented by a safe, user-facing status."""


class _ProductionBackend:
    """Lazy imports keep mock tests independent of optional device libraries."""

    def memory(self, config, character):
        from memory_server_client import MemoryServerClient
        return MemoryServerClient(config.memory_server_url, config.memory_user_id,
                                  config.memory_api_key, character)

    def tts(self, config):
        from tts_client import CosyVoiceTTSClient
        return CosyVoiceTTSClient.from_config(config)

    def wake(self, config):
        from .configuration import SHERPA_MODEL_DIRECTORY, ZIPFORMER_174M, verified_wake_model
        from wakeword.factory import create_wakeword_detector
        # Runs in the wake worker, never in the audio callback or the UI thread.
        directory = config.profile.wake_model_path
        if directory and directory.name == ZIPFORMER_174M:
            if verified_wake_model(directory):
                try:
                    return create_wakeword_detector(config, prefer_name=True)
                except (OSError, RuntimeError, ValueError, TypeError):
                    pass
            fallback = directory.with_name(SHERPA_MODEL_DIRECTORY)
            config = replace(config, profile=replace(config.profile, wake_model_path=fallback))
        return create_wakeword_detector(config, prefer_name=True)

    async def wake_profile(self, config):
        return await fetch_wake_profile(config)

    def audio(self, config):
        from audio.sounddevice_io import SoundDeviceAudioIO
        profile = config.profile
        return SoundDeviceAudioIO(sample_rate=profile.sample_rate,
                                  chunk_ms=profile.chunk_ms,
                                  input_device=profile.input_device,
                                  output_device=profile.output_device)

    def instructions(self, config, context, use_tts):
        from document_search import with_document_rules
        from session_prompt import build_instructions
        from spoken_response import add_spoken_tts_instructions
        instructions, location = build_instructions(
            context, fallback_instructions=config.profile.instructions)
        if use_tts:
            instructions = add_spoken_tts_instructions(instructions)
        return with_document_rules(instructions, (context.get("user") or {}).get("document_search")), location

    def default_language(self, instructions):
        from reply_language import instructions_for
        return instructions_for(instructions, "ko")

    def prepare_tools(self, config, character, location, *, search_context=None):
        from tools import set_default_location, set_memory_server_config
        set_memory_server_config(base_url=config.memory_server_url,
                                 user_id=config.memory_user_id,
                                 api_key=config.memory_api_key, character_id=character,
                                 search_context=search_context)
        if location:
            set_default_location(location)

    async def session(self, config, *, instructions, voice, tts, memory, ui,
                      camera, control, language_session, character,
                      proactive=None, notification=None, document_scope=None, audio=None):
        from document_search import tools_for_scope
        from console_session import run_console_session
        from realtime_client import RealtimeClient, RealtimeClientOptions
        from reply_language import TOOL as LANGUAGE_TOOL
        from tools import TOOL_DEFINITIONS

        profile = config.profile
        barge_in = ((profile.aec_enabled and profile.barge_in_enabled)
                    or (tts is not None and config.tts_barge_in_enabled))
        studio = getattr(ui, 'studio', False) is True
        rehearsal = getattr(ui, 'rehearsal', None) if studio else None
        tools = tools_for_scope(TOOL_DEFINITIONS, document_scope)
        # Account memory and document permissions stay identical during an
        # alarm demonstration. Only the optional reminder and clock are local.
        alarm = rehearsal if rehearsal and (not document_scope or document_scope["use_memory"]) else None
        client = RealtimeClient(RealtimeClientOptions(
            api_key=config.api_key, model=config.model, voice=voice,
            instructions=instructions, language="", transcription_prompt="",
            barge_in_enabled=barge_in, vad_threshold=profile.vad_threshold,
            vad_prefix_padding_ms=max(500, profile.vad_prefix_padding_ms),
            vad_silence_duration_ms=profile.vad_silence_duration_ms,
            transcribe_model=config.transcribe_model,
            reasoning_effort="medium",
            tools=tools + ((LANGUAGE_TOOL,) if language_session else ()),
            output_modality="text" if tts is not None else "audio"))
        if audio is None:
            audio = self.audio(config)
        return await run_console_session(
            client, audio, idle_timeout_seconds=30, barge_in_enabled=barge_in,
            playback_guard_seconds=0.08,
            ease_qwen_ending=True,
            character_id=character, memory_server_client=memory,
            tts_client=tts, tts_max_chars=config.tts_max_chars, ui=ui,
            gesture_input=camera, shared_gesture=True, session_control=control,
            language_session=language_session, proactive=proactive, notification=notification,
            document_scope=document_scope,
            **({'alarm_tools': alarm.execute} if alarm is not None else {}))


def _save_status(saved):
    """A successful label requires the server's raw upload and P5 acknowledgements."""
    if not isinstance(saved, dict) or not saved.get("session_id"):
        raise ValueError("Missing upload acknowledgement")
    queue = saved.get("memory_queue")
    if not isinstance(queue, dict) or type(queue.get("enqueued")) is not bool:
        raise ValueError("Missing queue acknowledgement")
    if not queue["enqueued"]:
        return "raw_saved", None
    result = saved.get("extract_result")
    if not isinstance(result, dict) or result.get("status") not in {"waiting", "saved", "busy"}:
        raise ValueError("Missing memory acknowledgement")
    pending = result.get("pending_count")
    if pending is not None and (type(pending) is not int or pending < 0):
        raise ValueError("Invalid pending count")
    return result["status"], pending


class Conversation:
    def __init__(self, config, ui, camera, *, backend=None):
        self.config, self.ui, self.camera = config, ui, camera
        self._studio_event = getattr(ui, "studio_event", None) if getattr(ui, "studio", False) is True else None
        self._backend = backend or _ProductionBackend()
        self._changed = asyncio.Event()
        self._control = None
        self._run_task = self._session_task = self._wake_task = None
        self._check_task = None
        self._detector = None
        self._original_phrases = getattr(config.profile, "wake_phrases", ())
        self._phrases = robot_wake_phrases(None, self._original_phrases)
        self._start_requested = self._closing = self._wake_enabled = False
        self._wake_failed = False
        self._start_payload = (None, None)
        self._end_generation = 0
        self._stage = "idle"
        ui.update(mode="idle", wake_enabled=False, wake_status="off", wake_label=self._phrases[0],
                  wake_testing=False)

    @property
    def active(self):
        return self._stage != "idle" or self._start_requested or (self._session_task is not None
                                        and not self._session_task.done())

    def start(self, *, proactive=None, notification=None):
        """Queue one explicit session; repeated button presses never queue repeats."""
        if self._closing or self.active or self._check_task is not None:
            return False
        self._start_payload = (proactive, notification)
        self._start_requested = True
        self._changed.set()
        return True

    def end(self):
        self._end_generation += 1
        self._start_requested = False
        if self._session_task is not None and not self._session_task.done():
            if self._stage == "preparing" or (self._stage == "talking"
                                              and self.ui.state.get("mode") == "connecting"):
                # Cancel the connection and release any buffered input.
                self._session_task.cancel()
            elif self._stage == "talking" and self._control is not None:
                with suppress(asyncio.QueueFull):
                    self._control.put_nowait("sleep")
        self._changed.set()

    def set_wake(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("호출어 설정을 확인해 주세요.")
        if self._closing:
            return
        self._wake_enabled = enabled
        self._wake_failed = False
        self.ui.update(wake_enabled=enabled,
                       wake_status="loading" if enabled and not self.active else "off")
        self._changed.set()

    async def set_wake_check(self, enabled):
        if not enabled:
            if self._check_task is not None:
                task = self._check_task
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            return
        if self._check_task is not None:
            return
        if (self._closing or self.active or not self._wake_enabled or self._wake_failed
                or self._wake_task is None or self._wake_task.done()
                or self.ui.state.get("wake_status") != "ready"
                or not hasattr(self._detector, "set_monitor")):
            raise ValueError("호출 대기 중에만 확인할 수 있습니다.")
        self._check_task = asyncio.create_task(run_wake_console(self._detector, lambda: self._phrases[0]))
        self._check_task.add_done_callback(self._check_finished)
        self.ui.update(wake_testing=True, notice="")

    def _check_finished(self, task):
        self._check_task = None
        self.ui.update(wake_testing=False)
        if not task.cancelled() and task.exception() is not None:
            self.ui.update(notice="호출어 확인 창을 열 수 없습니다.")

    async def _check_account(self):
        self.ui.update(account_status="확인 중")
        try:
            memory = self._backend.memory(self.config, self.ui.character_id)
            ok = memory.enabled and await memory.verify()
        except Exception:
            ok = False
        self.ui.update(account_status="인증 확인" if ok else "연결 실패", account_ready=bool(ok))
        if not ok:
            self.ui.update(notice="기억 서버 연결 실패. 대화 시작 때 다시 확인합니다.")

    async def _select_output(self):
        self.ui.update(tts_status="연결 확인 중", tts_model=None)
        try:
            if self.config.output_mode == "cosyvoice_tts":
                client = self._backend.tts(self.config)
                selected = await client.with_account_voice()
                if isinstance(selected, str):
                    self.ui.update(tts_status="계정 설정 확인", tts_model="Realtime · " + selected)
                    return selected, None
                await selected.verify()
                self.ui.update(tts_status="서버 연결됨", tts_model=selected.tts_model)
                return self.config.profile.voice, selected
            self.ui.update(tts_status="계정 설정 확인", tts_model="Realtime · " + self.config.profile.voice)
            return self.config.profile.voice, None
        except Exception:
            self.ui.update(tts_status="연결 실패",
                           notice="음성 서버 연결 실패. 대화 시작 때 다시 확인합니다.")
            raise _SetupError from None

    async def _check_output(self):
        with suppress(_SetupError):
            await self._select_output()

    async def _refresh_wake_name(self):
        if self.active or self._closing:
            return
        name, aliases = await self._backend.wake_profile(self.config)
        if self.active or self._closing:
            return
        phrases = robot_wake_phrases(name, self._original_phrases, aliases)
        if self._phrases != phrases:
            if self._detector is not None:
                self._detector.set_wake_phrases(phrases)
            self._phrases = phrases
            self.ui.update(wake_label=phrases[0])

    async def _sync_wake_name(self):
        if not hasattr(self._backend, "wake_profile"):
            return
        while not self._closing:
            # A failed refresh leaves both the last recognized phrases and label intact.
            with suppress(Exception):
                await self._refresh_wake_name()
            await asyncio.sleep(8)

    async def _conversation(self, proactive=None, notification=None):
        language_session = None
        audio = None
        self._stage = "preparing"
        self._control = asyncio.Queue(maxsize=1)
        save_memory = self.ui.state.get("memory_enabled", True) is True
        character = self.ui.character_id
        self.ui.update(mode="connecting", notice="", wake_status="off")
        try:
            # The wake listener is already closed. Buffer only explicit user
            # starts locally while setup runs. The session owns the uplink.
            if proactive is None and notification is None:
                audio = self._backend.audio(self.config)
                await audio.start_input()
            voice, tts = await self._select_output()
            memory = self._backend.memory(self.config, character)
            self.ui.update(memory_status="loading", memory_pending_count=None)
            try:
                if not memory.enabled:
                    raise _SetupError
                context = await memory.get_memory_pack()
                if (not isinstance(context, dict) or not isinstance(context.get("text"), str)
                        or not context["text"].strip()):
                    raise _SetupError
            except Exception:
                self.ui.update(memory_status="error", account_status="연결 실패", account_ready=False,
                               notice="기억을 불러오지 못했습니다. 연결을 확인하고 다시 시작해 주세요.")
                raise _SetupError from None
            self.ui.update(memory_status="ready", account_status="인증 확인", account_ready=True)
            scope = (context.get("user") or {}).get("document_search")
            if scope and not scope["use_memory"] and (proactive is not None or notification is not None):
                self.ui.update(mode="idle", notice="문서 전용 대화 중에는 자동 알림을 읽지 않습니다.")
                return
            instructions, location = self._backend.instructions(self.config, context, tts is not None)
            self._backend.prepare_tools(self.config, character, location, search_context=context)
            languages = getattr(self.ui, "languages", None)
            if languages is not None:
                language_session = await languages.begin(instructions)
                instructions = language_session.instructions
            else:
                instructions = self._backend.default_language(instructions)
            self._stage = "talking"
            _, transcript, _, _ = await self._backend.session(
                self.config, instructions=instructions, voice=voice, tts=tts,
                memory=memory, ui=self.ui, camera=self.camera, control=self._control,
                language_session=language_session, character=character,
                proactive=proactive, notification=notification, audio=audio,
                **({"document_scope": scope} if scope else {}))
            # UI saving changes cannot alter the setting captured at conversation start.
            if transcript and save_memory:
                self._stage = "saving"
                self.ui.update(mode="saving", memory_status="saving", memory_pending_count=None)
                try:
                    saved = await memory.save_session(transcript, extract=True)
                    status, pending = _save_status(saved)
                    self.ui.update(memory_status=status, memory_pending_count=pending)
                except Exception as exc:
                    raw_saved = getattr(exc, "raw_saved", False) is True
                    self.ui.update(memory_status="raw_saved" if raw_saved else "error",
                                   memory_pending_count=None,
                                   notice=("원문 저장 완료 · 일정·기억 처리 상태 확인 필요" if raw_saved else
                                           "대화 저장 확인 실패. 원문 재전송 대기 상태를 확인해 주세요."))
            elif not save_memory:
                self.ui.update(memory_status="disabled", memory_pending_count=None)
        except _SetupError:
            pass
        except asyncio.CancelledError:
            raise
        except Exception:
            self.ui.update(notice="대화 연결 실패. 음성 서버와 마이크를 확인하고 다시 시작해 주세요.")
        finally:
            # The session normally stops the streams itself. The idempotent
            # stop also covers setup failures and cancellation before handoff.
            if audio is not None:
                with suppress(Exception):
                    await audio.stop()
            if language_session is not None:
                language_session.finish()
            self._control = None
            self._stage = "idle"
            self.ui.update(mode="idle")

    async def _listen(self):
        try:
            if self._detector is None:
                self.ui.update(wake_status="loading")
                creating = asyncio.create_task(asyncio.to_thread(self._backend.wake, self.config))
                try:
                    self._detector = await asyncio.shield(creating)
                except asyncio.CancelledError:
                    # Cancellation cannot stop model loading in a worker thread.
                    # Own and close its result instead of leaking a late detector.
                    with suppress(Exception):
                        detector = await creating
                        await asyncio.to_thread(detector.close)
                    raise
            if self._closing or not self._wake_enabled:
                return None
            if hasattr(self._detector, "set_wake_phrases"):
                self._detector.set_wake_phrases(self._phrases)
            if self._studio_event and hasattr(self._detector, "set_partial_listener"):
                self._detector.set_partial_listener(lambda text: self._studio_event("wake", text))
            self.ui.update(wake_status="ready", wake_model=getattr(self._detector, "model_label", ""))
            try:
                phrase = await self._detector.wait_for_wake_phrase()
                return phrase if self._check_task is None else None
            finally:
                if self._studio_event and hasattr(self._detector, "set_partial_listener"):
                    self._detector.set_partial_listener(None)
                await self.set_wake_check(False)
        except asyncio.CancelledError:
            raise
        except Exception:
            self._wake_failed = True
            self.ui.update(wake_status="error",
                           notice="호출어 감지 실패. 대화 시작 버튼을 사용하거나 호출어를 다시 켜 주세요.")
            await self._close_detector()
            return None

    async def _stop_wake(self):
        task, self._wake_task = self._wake_task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if not self._wake_failed:
            self.ui.update(wake_status="off")

    async def _close_detector(self):
        detector, self._detector = self._detector, None
        if detector is not None:
            with suppress(Exception):
                await asyncio.to_thread(detector.close)

    async def run(self):
        if self._run_task is not None:
            raise RuntimeError("Conversation controller is already running")
        if self._closing:
            return
        self._run_task = asyncio.current_task()
        name_sync = asyncio.create_task(self._sync_wake_name())
        try:
            # These requests only authenticate and read voice/health settings.
            # No memory-pack retrieval, synthesis, microphone or camera here.
            await asyncio.gather(self._check_account(), self._check_output())
            while not self._closing:
                self._changed.clear()
                if self._start_requested:
                    self._stage = "preparing"
                    generation = self._end_generation
                    payload = self._start_payload
                    if self._wake_task is not None and self._wake_task.done():
                        if not self._wake_task.cancelled() and self._wake_task.result():
                            payload = (None, None)
                    self._start_requested = False
                    await self._stop_wake()  # Wait until the wakeword input stream exits.
                    if self._closing:
                        break
                    if generation != self._end_generation:
                        self._stage = "idle"
                        continue
                    self._session_task = asyncio.create_task(self._conversation(*payload))
                    try:
                        await self._session_task
                    except asyncio.CancelledError:
                        if asyncio.current_task().cancelling():
                            raise
                    finally:
                        self._session_task = None
                        # end() can cancel the task before its first instruction.
                        self._stage = "idle"
                    continue
                if self._wake_enabled and not self._wake_failed:
                    if self._wake_task is None:
                        self._wake_task = asyncio.create_task(self._listen())
                    changed = asyncio.create_task(self._changed.wait())
                    try:
                        done, _ = await asyncio.wait((self._wake_task, changed),
                                                     return_when=asyncio.FIRST_COMPLETED)
                        if self._wake_task in done:
                            phrase = self._wake_task.result()
                            self._wake_task = None
                            if (phrase and self._wake_enabled and not self._closing
                                    and not self.ui.state.get('rehearsal_busy')):
                                if self._studio_event:
                                    self._studio_event("wake_match", phrase)
                                self._start_payload = (None, None)
                                self._start_requested = True
                        else:
                            await self._stop_wake()
                    finally:
                        changed.cancel()
                        await asyncio.gather(changed, return_exceptions=True)
                else:
                    await self._stop_wake()
                    await self._changed.wait()
        finally:
            self._closing = True
            name_sync.cancel()
            await asyncio.gather(name_sync, return_exceptions=True)
            self._wake_enabled = False
            await self._stop_wake()
            if self._session_task is not None:
                self._session_task.cancel()
                await asyncio.gather(self._session_task, return_exceptions=True)
            await self._close_detector()
            self.ui.update(mode="idle", wake_enabled=False, wake_status="off")

    async def close(self):
        self._closing = True
        self._wake_enabled = False
        self.end()
        self._changed.set()
        task = self._run_task
        if task is not None and task is not asyncio.current_task() and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), 8)
            except TimeoutError:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            except asyncio.CancelledError:
                raise
        else:
            await self._stop_wake()
            await self._close_detector()
        self.ui.update(wake_enabled=False, wake_status="off")
