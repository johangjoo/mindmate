"""Live-only duplex audio and Responses tool loop; caller owns persistence.

STOP closes this Live session. It never sends Realtime cancellation events or
resumes on a transcript/acknowledgement. The caller owns opt-in memory storage.
"""
from __future__ import annotations

import asyncio
from array import array
import base64
import binascii
from collections import OrderedDict
import inspect
import json
import math
import sys
import time
from uuid import uuid4

import tools as local_tools
from live_tts import LiveTTSQueue

FAREWELL_WAIT_SECONDS = 15.0
FAREWELL_QUIET_SECONDS = .6


class TranscriptBuffer:
    """Keep exact fragments and timeline metadata, independent of playback."""
    def __init__(self):
        self.fragments = []
        self.ids = set()
        self.characters = 0

    def append(self, event):
        role = {'session.input_transcript.delta': 'user',
                'session.output_transcript.delta': 'assistant'}.get(event.get('type'))
        identifier, text = event.get('event_id'), event.get('delta')
        start, end = event.get('start_ms'), event.get('end_ms')
        if (role is None or not isinstance(identifier, str) or not identifier
                or not isinstance(text, str) or not text
                or any(type(value) not in (int, float) or not math.isfinite(value)
                       for value in (start, end)) or not 0 <= start <= end):
            return False
        if identifier in self.ids:
            return False
        if len(self.fragments) >= 20000 or self.characters + len(text) > 4_000_000:
            raise ValueError('live_transcript_limit')
        self.ids.add(identifier)
        self.characters += len(text)
        self.fragments.append(dict(role=role, text=text, start_ms=start, end_ms=end,
                                   event_id=identifier, order=len(self.fragments)))
        return True

    def turns(self, *, assistant_completed=None):
        turns = []
        fragments = []
        for fragment in self.fragments:
            if fragment['role'] == 'assistant' and assistant_completed is not None:
                text = fragment['text'][:assistant_completed.get(fragment['event_id'], 0)]
                if not text:
                    continue
                fragment = dict(fragment, text=text)
            fragments.append(fragment)
        for fragment in sorted(fragments, key=lambda row: (row['start_ms'], row['end_ms'], row['order'])):
            if turns and turns[-1]['role'] == fragment['role']:
                turns[-1]['text'] += fragment['text']
            else:
                turns.append(dict(role=fragment['role'], text=fragment['text']))
        return turns


def _identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 512


def _audible(pcm):
    """Activity indicator only; microphone forwarding never depends on this."""
    if not pcm or len(pcm) % 2:
        return False
    samples = array('h', pcm)
    if sys.byteorder != 'little':
        samples.byteswap()
    return sum(value * value for value in samples) >= len(samples) * 100**2


def _arguments(raw):
    def finite(value, depth=0):
        if depth > 32 or (type(value) is float and not math.isfinite(value)):
            raise ValueError('invalid_arguments')
        if isinstance(value, dict):
            for item in value.values():
                finite(item, depth + 1)
        elif isinstance(value, list):
            for item in value:
                finite(item, depth + 1)
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate_argument')
            result[key] = value
        return result
    def invalid_constant(value):
        raise ValueError('invalid_argument_number')
    if not isinstance(raw, str) or len(raw) > 65536:
        raise ValueError('invalid_arguments')
    result = json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid_constant)
    if not isinstance(result, dict):
        raise ValueError('invalid_arguments')
    finite(result)
    return result


class _LiveSession:
    def __init__(self, client, audio, idle_timeout, *, ui, gesture, shared_gesture,
                 controls, on_transcript, response_latency, character_id='study',
                 tts_client=None, tts_max_chars=180):
        self.client, self.audio = client, audio
        self.idle_timeout = idle_timeout
        self.ui, self.gesture, self.shared_gesture = ui, gesture, shared_gesture
        self.controls, self.on_transcript = controls, on_transcript
        self.response_latency = response_latency
        self.transcript = TranscriptBuffer()
        self.stop_event = asyncio.Event()
        self.reason, self.closing, self.epoch = 'sleep', False, 0
        self.last_activity = self.started_at = time.monotonic()
        self.audible_until = 0.0
        self.receiver = self.uplink = None
        self.tool_tasks = set()
        self.events = OrderedDict()
        self.current_responses = {}
        self.groups = {}
        self.calls = set()
        self.wire_lock = asyncio.Lock()
        self.allowed_tools = {tool['name'] for tool in local_tools.session_tools()}
        self.tts = (LiveTTSQueue(tts_client, audio, character_id=character_id, max_chars=tts_max_chars)
                    if tts_client is not None else None)
        self.natural_draining = False
        self.remote_closed = False
        self.farewell_started = self.farewell_last_output = None
        self.tts_was_busy = False

    def update(self, **changes):
        if self.ui is not None:
            self.ui.update(**changes)

    async def publish_transcript(self):
        if self.on_transcript is not None:
            result = self.on_transcript(self.transcript.turns())
            if inspect.isawaitable(result):
                await result

    def stop(self, reason, *, drain=False):
        if self.closing and not (self.natural_draining and not drain):
            return
        self.reason, self.closing = reason, True
        self.epoch += 1
        if drain and self.tts is not None:
            self.natural_draining = True
            self.tts.begin_drain()
            return
        self.natural_draining = False
        if self.tts is not None:
            self.tts.abort()
        self.audio.clear_output_audio()
        self.audio.reset_output_tracking()
        self.stop_event.set()

    def current(self, key, epoch):
        group = self.groups.get(key)
        return (not self.closing and self.farewell_started is None
                and epoch == self.epoch and group is not None
                and group['valid'] and self.current_responses.get(key[0]) == key[1])

    def register_response(self, delegation, response):
        if not _identifier(delegation) or not _identifier(response):
            return None
        key = delegation, response
        if key in self.groups:
            return key if self.current_responses.get(delegation) == response else None
        self.current_responses[delegation] = response
        self.groups.setdefault(key, dict(valid=True, completed=False, flushed=False,
                                        calls={}, results={}))
        return key

    async def handle_event(self, event):
        if not isinstance(event, dict):
            return
        kind = event.get('type')
        if kind in ('session.input_transcript.delta', 'session.output_transcript.delta'):
            if kind == 'session.output_transcript.delta' and self.closing:
                return
            if self.transcript.append(event):
                self.last_activity = time.monotonic()
                await self.publish_transcript()
                if kind == 'session.output_transcript.delta' and self.tts is not None:
                    fragment = self.transcript.fragments[-1]
                    self.tts.feed(event['delta'], event_id=fragment['event_id'],
                        start_ms=fragment['start_ms'], end_ms=fragment['end_ms'], order=fragment['order'])
                    if self.farewell_started is not None:
                        self.farewell_last_output = time.monotonic()
            return
        identifier = event.get('event_id')
        if _identifier(identifier):
            if identifier in self.events:
                return
            self.events[identifier] = None
            if len(self.events) > 8192:
                self.events.popitem(last=False)
        if kind == 'session.closed':
            self.remote_closed = True
            self.stop('sleep', drain=True)
            return
        if self.closing:
            return
        if kind == 'error':
            self.update(notice='Live 연결 또는 처리 상태를 확인해 주세요.')
            self.stop('error')
            return
        if kind == 'session.output_audio.delta':
            if self.tts is not None:
                return
            encoded = event.get('delta')
            if not isinstance(encoded, str) or len(encoded) > 2_000_000:
                self.stop('error')
                return
            try:
                pcm = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error):
                self.stop('error')
                return
            if len(pcm) % 2:
                self.stop('error')
                return
            if pcm:
                if _audible(pcm):
                    now = time.monotonic()
                    self.audible_until = max(self.audible_until, now
                        + self.audio.get_buffered_output_duration() + len(pcm)/48000)
                    self.last_activity = self.audible_until
                self.audio.queue_output_audio(pcm)
            return
        if kind == 'session.delegation.created':
            if event.get('target') == 'responses':
                self.register_response(event.get('delegation_id'), event.get('response_id'))
            return
        if kind != 'response.event':
            return
        nested, delegation = event.get('event'), event.get('delegation_id')
        if not isinstance(nested, dict) or not _identifier(delegation):
            return
        event_type = nested.get('type')
        response = nested.get('response')
        if event_type == 'response.created':
            if isinstance(response, dict):
                self.register_response(delegation, response.get('id'))
            return
        response_id = (response.get('id') if isinstance(response, dict) else None)
        response_id = response_id or nested.get('response_id') or self.current_responses.get(delegation)
        key = delegation, response_id
        if not self.current(key, self.epoch):
            return
        group = self.groups[key]
        if event_type in ('response.failed', 'response.incomplete', 'response.cancelled'):
            group['valid'] = False
        elif event_type == 'response.completed':
            if isinstance(response, dict) and response.get('status', 'completed') == 'completed':
                if group['completed']:
                    return
                group['completed'] = True
                # Search can leave the machine. Wait for the full backend turn.
                for call_id, item in group['calls'].items():
                    if item.get('name') == 'search_web':
                        self.schedule(self.execute_tool(key, call_id, self.epoch))
                self.schedule(self.flush_group(key, self.epoch))
        elif event_type == 'response.output_item.done':
            item = nested.get('item')
            if not isinstance(item, dict) or item.get('type') != 'function_call' or group['flushed']:
                return
            call_id = item.get('call_id')
            if not _identifier(call_id) or call_id in self.calls:
                return
            if len(self.calls) >= 512:
                self.stop('error')
                return
            self.calls.add(call_id)
            group['calls'][call_id] = dict(item)
            self.last_activity = time.monotonic()
            if item.get('name') != 'search_web' or group['completed']:
                self.schedule(self.execute_tool(key, call_id, self.epoch))

    def schedule(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tool_tasks.add(task)
        task.add_done_callback(self.tool_tasks.discard)
        task.add_done_callback(self.tool_finished)

    def tool_finished(self, task):
        if not task.cancelled() and task.exception() is not None and not self.closing:
            self.update(notice='Live 도구 처리 상태를 확인해 주세요.')
            self.stop('error')

    async def execute_tool(self, key, call_id, epoch):
        if not self.current(key, epoch):
            return
        item = self.groups[key]['calls'][call_id]
        name = item.get('name')
        try:
            if name not in self.allowed_tools or (name == 'search_web' and item.get('status', 'completed') != 'completed'):
                raise ValueError('unsupported_tool')
            arguments = _arguments(item.get('arguments'))
        except (ValueError, TypeError, RecursionError):
            result = {'ok': False, 'message': '지원하지 않는 도구 요청입니다.'}
        else:
            try:
                result = await asyncio.to_thread(local_tools.execute, name, arguments)
            except Exception:
                result = {'ok': False, 'message': '도구 실행을 완료하지 못했습니다.'}
        if not self.current(key, epoch):
            return
        try:
            encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
            if len(encoded) > 65536 or len(encoded.encode("utf-8")) > 128 * 1024:
                raise ValueError('tool_output_limit')
        except (ValueError, TypeError, RecursionError):
            result = {'ok': False, 'message': '도구 결과를 확인하지 못했습니다.'}
            encoded = json.dumps(result, ensure_ascii=False)
        self.groups[key]['results'][call_id] = (encoded, isinstance(result, dict) and result.get('action') == 'end_session')
        await self.flush_group(key, epoch)

    async def flush_group(self, key, epoch):
        async with self.wire_lock:
            if not self.current(key, epoch):
                return
            group = self.groups[key]
            if (group['flushed'] or not group['completed'] or not group['calls']
                    or set(group['calls']) != set(group['results'])):
                return
            group['flushed'] = True
            should_end = False
            for call_id in group['calls']:
                if not self.current(key, epoch):
                    return
                encoded, end = group['results'][call_id]
                should_end |= end
                await self.client.send_event(dict(type='response.item.create', event_id=uuid4().hex,
                    item=dict(type='function_call_output', call_id=call_id, output=encoded)))
            if not self.current(key, epoch):
                return
            if should_end and self.tts is not None:
                # Install before awaiting the send: a fast relay can deliver
                # farewell deltas before response.create returns to this task.
                self.farewell_started = time.monotonic()
                self.farewell_last_output = None
            await self.client.send_event(dict(type='response.create', event_id=uuid4().hex))
            if should_end and self.tts is None and self.current(key, epoch):
                self.stop('sleep')

    async def stream_input(self):
        while not self.closing:
            chunk = await self.audio.read_input_chunk()
            if not self.closing:
                zero = (self.tts is not None and self.tts.should_zero_input(
                    getattr(chunk, 'captured_at', None), len(chunk.pcm16)))
                pcm = bytes(len(chunk.pcm16)) if zero else chunk.pcm16
                if not zero and _audible(pcm):
                    self.last_activity = max(self.last_activity, time.monotonic())
                await self.client.send_input_audio(pcm)

    async def run(self):
        try:
            await self.client.connect()
            await self.audio.start()
            if self.tts is not None:
                self.tts.start()
            self.started_at = self.last_activity = time.monotonic()
            self.update(mode='listening')
            if self.gesture is not None:
                self.gesture.start()
            self.receiver = asyncio.create_task(self.client.receive_events(self.handle_event))
            self.uplink = asyncio.create_task(self.stream_input())
            while not self.stop_event.is_set():
                if self.controls is not None and not self.controls.empty():
                    command = self.controls.get_nowait()
                    if command in ('sleep', 'end', 'stop'):
                        self.stop('stop' if command == 'stop' else 'sleep')
                        break
                if self.gesture is not None and self.gesture.take_stop(not_before=self.started_at):
                    self.stop('stop')
                    break
                for task in (self.receiver, self.uplink):
                    if task.done():
                        if self.natural_draining and (task is self.uplink or
                                (task is self.receiver and self.remote_closed)):
                            continue
                        self.stop('error')
                        break
                tts_busy = self.tts is not None and self.tts.busy
                if self.tts is not None:
                    tts_pending = not self.tts.drained
                    self.last_activity = max(self.last_activity, self.tts.completed_at)
                    if self.tts_was_busy and not tts_pending:
                        self.last_activity = time.monotonic()
                    self.tts_was_busy = tts_pending
                else:
                    tts_pending = False
                if tts_pending and self.tts.wall_remaining <= 0:
                    self.update(notice='음성 재생 제한 시간을 넘어 대화를 종료했습니다.')
                    self.stop('error')
                if self.tts is not None and self.tts.error_code:
                    self.update(notice=('선택한 음성과 서버 응답이 다릅니다. 음성 설정을 확인해 주세요.'
                        if self.tts.error_code == 'model_mismatch'
                        else '음성을 재생하지 못했습니다. 음성 서버 연결을 확인해 주세요.'))
                    self.stop('error')
                buffered = ((self.audio.get_buffered_output_duration() > 0
                             or self.audio.get_output_drain_remaining() > 0)
                            if self.tts is not None else
                            (time.monotonic() < self.audible_until
                             and self.audio.get_buffered_output_duration() > 0))
                if not self.closing or self.natural_draining:
                    self.update(mode='speaking' if buffered else 'thinking' if self.tool_tasks or tts_busy else 'listening')
                if self.natural_draining:
                    if self.tts.drained:
                        self.natural_draining = False
                        self.stop_event.set()
                    elif self.tts.wall_remaining <= 0:
                        self.update(notice='음성 재생을 마치지 못해 대화를 종료했습니다.')
                        self.stop('error')
                elif self.farewell_started is not None and not self.closing:
                    now = time.monotonic()
                    if ((self.farewell_last_output is not None
                            and now-self.farewell_last_output >= FAREWELL_QUIET_SECONDS)
                            or now-self.farewell_started >= FAREWELL_WAIT_SECONDS):
                        self.stop('sleep', drain=True)
                elif (not self.closing and not buffered and not tts_pending and not self.tool_tasks
                        and time.monotonic()-self.last_activity >= self.idle_timeout):
                    self.stop('sleep', drain=True)
                try:
                    await asyncio.wait_for(self.stop_event.wait(), .05)
                except TimeoutError:
                    pass
        except asyncio.CancelledError:
            self.stop('sleep')
            raise
        except Exception:
            self.stop('error')
            self.update(notice='Live 연결 또는 오디오 상태를 확인해 주세요.')
        finally:
            cleanup = asyncio.create_task(self.finish())
            cancelled = False
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    cancelled = True
            await cleanup
            if cancelled:
                raise asyncio.CancelledError
        return self.reason, self.transcript.turns(assistant_completed=(
            self.tts.completed_fragments if self.tts is not None else None)), None, None

    async def finish(self):
        self.stop(self.reason)
        if self.tts is not None:
            self.tts.abort()
        pending = [task for task in (self.uplink, *self.tool_tasks) if task is not None]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        def failed():
            if self.reason != 'stop':
                self.reason = 'error'
            self.update(notice='Live 종료 확인을 받지 못했습니다.')
        try:
            await self.audio.stop()
        except Exception:
            failed()
        self.update(mode='closing')
        try:
            if not await self.client.close():
                failed()
        except Exception:
            failed()
        finally:
            if self.tts is not None:
                if not await self.tts.close():
                    failed()
            if self.receiver is not None:
                try:
                    # close() has finished the single reader. Consume its entire
                    # FIFO, including final transcripts, before returning turns.
                    await asyncio.shield(self.receiver)
                except (Exception, asyncio.CancelledError):
                    self.receiver.cancel()
                    await asyncio.gather(self.receiver, return_exceptions=True)
            if self.gesture is not None and not self.shared_gesture:
                try:
                    await asyncio.to_thread(self.gesture.close)
                except Exception:
                    failed()
            if self.response_latency is not None:
                self.response_latency.close()
            try:
                await self.publish_transcript()
            except Exception:
                failed()


async def run_live_session(client, audio_io, awake_idle_seconds, *, character_id='study',
                           memory_server_client=None, ui=None, gesture_input=None,
                           shared_gesture=True, session_control=None, on_transcript=None,
                           response_latency=None, tts_client=None, tts_max_chars=180):
    """Return original observed turns; caller performs its existing opt-in save."""
    if type(awake_idle_seconds) not in (int, float) or not math.isfinite(awake_idle_seconds) or awake_idle_seconds <= 0:
        raise ValueError('invalid_live_idle_timeout')
    session = _LiveSession(client, audio_io, awake_idle_seconds, ui=ui, gesture=gesture_input,
        shared_gesture=shared_gesture, controls=session_control, on_transcript=on_transcript,
        response_latency=response_latency, character_id=character_id,
        tts_client=tts_client, tts_max_chars=tts_max_chars)
    return await session.run()
