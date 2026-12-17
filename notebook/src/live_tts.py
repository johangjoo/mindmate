"""Bounded, ordered Live transcript speech; raw transcript storage stays separate."""
from __future__ import annotations

import asyncio
from collections import deque
from contextlib import aclosing
import math
import time

from spoken_response import prepare_spoken_tts_text, split_spoken_tts_text, spoken_language
from tts_client import TTSModelMismatchError


class LiveTTSError(RuntimeError):
    """Fixed local error code without remote response contents."""


class LiveTTSQueue:
    def __init__(self, client, audio, *, character_id='study', max_chars=180,
                 partial_seconds=.6, max_pending_chars=8192, max_segments=64,
                 max_audio_seconds=2.0, synthesis_timeout=120.0,
                 reorder_seconds=.08, max_fragments=256, close_timeout=1.0):
        if (type(max_chars) is not int or not 1 <= max_chars <= 8192
                or partial_seconds <= 0 or max_pending_chars < max_chars
                or max_segments < 1 or max_audio_seconds <= 0 or synthesis_timeout <= 0
                or reorder_seconds < 0 or max_fragments < 1 or close_timeout <= 0):
            raise ValueError('invalid_live_tts_limits')
        self.client, self.audio, self.character_id = client, audio, character_id
        self.max_chars, self.partial_seconds = max_chars, partial_seconds
        self.max_pending_chars, self.max_segments = max_pending_chars, max_segments
        self.max_audio_seconds, self.synthesis_timeout = max_audio_seconds, synthesis_timeout
        self.reorder_seconds, self.max_fragments, self.close_timeout = reorder_seconds, max_fragments, close_timeout
        self.fragments, self.seen_ids = [], set()
        self.outstanding = 0
        self.last_delta_at = self.work_started = None
        self.accepting, self.stopped, self.active = True, False, False
        self.epoch = self.sequence = self.arrival = 0
        self.emitted_boundary = None
        self.error_code = None
        self.task = None
        self.wake = asyncio.Event()
        self.completed_chars = 0
        self.completed_fragments = {}
        self.completed_at = 0.0
        self.current_tag, self.played = None, False
        self.echo_intervals = deque(maxlen=128)

    @property
    def pending(self):
        return ''.join(row['text'][row['offset']:] for row in self.fragments)

    @property
    def busy(self):
        return bool(self.fragments or self.active)

    @property
    def wall_remaining(self):
        return (self.synthesis_timeout if self.work_started is None else
                max(0.0, self.synthesis_timeout-(time.monotonic()-self.work_started)))

    @property
    def drained(self):
        return (not self.busy and self.audio.get_buffered_output_duration() <= 0
                and not self.audio.has_pending_playback_callback()
                and self.audio.get_output_drain_remaining() <= 0)

    def start(self):
        if self.task is None and not self.stopped:
            if not all(callable(getattr(self.audio, name, None)) for name in (
                    'set_playback_callback', 'has_pending_playback_callback', 'get_output_drain_remaining')):
                raise LiveTTSError('playback_tracking_unavailable')
            self.audio.set_playback_callback(self._on_played)
            self.task = asyncio.create_task(self._run())

    def feed(self, text, *, event_id=None, start_ms=None, end_ms=None, order=None):
        if not self.accepting or self.stopped:
            return
        if not isinstance(text, str):
            raise LiveTTSError('invalid_text')
        if not text:
            return
        if event_id is None:
            event_id = 'local-'+str(self.arrival)
            start_ms = end_ms = self.arrival
        if (not isinstance(event_id, str) or not event_id
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in (start_ms, end_ms))
                or not 0 <= start_ms <= end_ms):
            raise LiveTTSError('invalid_fragment')
        if event_id in self.seen_ids:
            return
        stable_order = self.arrival if order is None else order
        if type(stable_order) is not int or stable_order < 0:
            raise LiveTTSError('invalid_fragment')
        key = start_ms, end_ms, stable_order
        if self.emitted_boundary is not None and key < self.emitted_boundary:
            self.fail('late_transcript')
            raise LiveTTSError('late_transcript')
        if (self.outstanding+len(text) > self.max_pending_chars
                or len(self.fragments) >= self.max_fragments or len(self.seen_ids) >= 20000):
            self.fail('text_queue_full')
            raise LiveTTSError('text_queue_full')
        now = time.monotonic()
        if self.outstanding == 0:
            self.work_started = now
        self.last_delta_at = now
        self.fragments.append(dict(text=text, offset=0, key=key, event_id=event_id, arrived=now))
        self.fragments.sort(key=lambda row: row['key'])
        self.seen_ids.add(event_id)
        self.arrival += 1
        self.outstanding += len(text)
        remaining, count = self.pending, int(self.active)
        while remaining:
            cut = self._cut(remaining, final=True)
            remaining = remaining[cut:]
            count += 1
            if count > self.max_segments:
                self.fail('segment_queue_full')
                raise LiveTTSError('segment_queue_full')
        self.wake.set()

    def _cut(self, text, *, final):
        limit = min(len(text), self.max_chars)
        for index, char in enumerate(text[:limit]):
            boundary = char in '!?。！？\n'
            if char == '.':
                following = text[index+1:index+2]
                if not following:
                    boundary = final
                elif following.isspace():
                    boundary = True
            if boundary:
                cut = index+1
                while cut < limit and text[cut].isspace():
                    cut += 1
                return cut
        if len(text) >= self.max_chars:
            if not final and len(text) == limit and text.endswith('.'):
                return 0
            cut = text[:limit].rfind(' ')+1
            return cut if cut > 0 else limit
        return len(text) if final else 0

    def _take(self):
        now = time.monotonic()
        final = not self.accepting or now-self.last_delta_at >= self.partial_seconds
        cut = self._cut(self.pending, final=final)
        if not cut:
            return None
        left, contributing = cut, []
        for row in self.fragments:
            used = min(left, len(row['text'])-row['offset'])
            contributing.append((row, used))
            left -= used
            if left == 0:
                break
        if self.accepting and any(now-row['arrived'] < self.reorder_seconds for row, _ in contributing):
            return None
        original, mapping = [], []
        for row, used in contributing:
            start = row['offset']
            original.append(row['text'][start:start+used])
            row['offset'] += used
            mapping.append((row['event_id'], row['offset'], used))
            self.emitted_boundary = row['key']
        self.fragments = [row for row in self.fragments if row['offset'] < len(row['text'])]
        return ''.join(original), mapping

    def begin_drain(self):
        if not self.stopped:
            self.accepting = False
            self.wake.set()

    def fail(self, code):
        self.error_code = code
        self.abort()

    def abort(self):
        # Epoch changes before cancellation; detached transport cleanup cannot
        # replay PCM or mark any later text as heard.
        self.epoch += 1
        self.accepting, self.stopped = False, True
        self.fragments.clear()
        self.outstanding = 0
        self.current_tag = None
        self.audio.clear_output_audio()
        self.audio.reset_output_tracking()
        self.wake.set()
        if self.task is not None and self.task is not asyncio.current_task() and not self.task.done():
            self.task.cancel()

    async def close(self):
        self.abort()
        finished = True
        if self.task is not None:
            done, pending = await asyncio.wait({self.task}, timeout=self.close_timeout)
            finished = not pending
            if done:
                await asyncio.gather(*done, return_exceptions=True)
            else:
                self.error_code = self.error_code or 'close_timeout'
                self.task.add_done_callback(lambda task: None if task.cancelled() else task.exception())
            self.audio.set_playback_callback(None)
        return finished

    def _on_played(self, tag, at):
        if self.stopped or tag != self.current_tag:
            return
        self.played = True
        wall = time.time()+(at-time.monotonic())
        until = wall+self.audio.get_buffered_output_duration()+self.audio.get_output_drain_remaining()+.6
        if self.echo_intervals and wall <= self.echo_intervals[-1][1]:
            start, previous = self.echo_intervals.pop()
            self.echo_intervals.append((start, max(previous, until)))
        else:
            self.echo_intervals.append((wall, until))

    def should_zero_input(self, captured_at, pcm_bytes):
        if type(captured_at) not in (int, float):
            captured_at = time.time()
        start = captured_at-pcm_bytes/48000
        return any(start < end and captured_at >= begin for begin, end in self.echo_intervals)

    async def _synthesize(self, original, mapping, epoch):
        # Normalize only a completed speech segment; keep the raw mapping.
        language = spoken_language(original, getattr(self.client, 'response_language', 'ko'))
        client = (self.client.with_response_language(language)
                  if hasattr(self.client, 'with_response_language') else self.client)
        spoken = prepare_spoken_tts_text(original, response_language=language)
        self.sequence += 1
        self.current_tag = ('live-tts', epoch, self.sequence)
        self.played = False
        remaining = self.wall_remaining
        if remaining <= 0:
            raise LiveTTSError('playback_deadline')
        async with asyncio.timeout(remaining):
            for text in split_spoken_tts_text(spoken, max_chars=self.max_chars):
                carry = b''
                async with aclosing(client.stream_pcm(text, character_id=self.character_id)) as stream:
                    async for chunk in stream:
                        if self.stopped or epoch != self.epoch:
                            return
                        if self.wall_remaining <= 0:
                            raise LiveTTSError('playback_deadline')
                        if type(chunk) is not bytes or len(chunk) > int(self.max_audio_seconds*48000):
                            raise LiveTTSError('invalid_pcm')
                        pcm = carry+chunk
                        carry = pcm[-1:] if len(pcm) % 2 else b''
                        if carry:
                            pcm = pcm[:-1]
                        if not pcm:
                            continue
                        duration = len(pcm)/48000
                        while self.audio.get_buffered_output_duration()+duration > self.max_audio_seconds:
                            if self.stopped or epoch != self.epoch:
                                return
                            if self.wall_remaining <= 0:
                                raise LiveTTSError('playback_deadline')
                            await asyncio.sleep(.02)
                        if self.stopped or epoch != self.epoch:
                            return
                        self.audio.queue_output_audio(pcm, playback_tag=self.current_tag)
                    if carry:
                        raise LiveTTSError('invalid_pcm')
            while (self.audio.get_buffered_output_duration() > 0
                    or self.audio.has_pending_playback_callback()
                    or self.audio.get_output_drain_remaining() > 0):
                if self.stopped or epoch != self.epoch:
                    return
                if self.wall_remaining <= 0:
                    raise LiveTTSError('playback_deadline')
                await asyncio.sleep(.01)
            if self.stopped or epoch != self.epoch:
                return
            if spoken and not self.played:
                raise LiveTTSError('playback_unconfirmed')
            # Scheduled device-block drain is not acoustic measurement or a
            # claim that the Live model's response is complete.
            if self.echo_intervals:
                start, end = self.echo_intervals.pop()
                self.echo_intervals.append((start, max(end, time.time()+.6)))
            for event_id, end, used in mapping:
                self.completed_fragments[event_id] = end
                self.completed_chars += used
            self.completed_at = time.monotonic()
            self.current_tag = None

    async def _run(self):
        try:
            while not self.stopped:
                segment = self._take() if self.fragments else None
                if segment is not None:
                    original, mapping = segment
                    self.active = True
                    try:
                        await self._synthesize(original, mapping, self.epoch)
                    finally:
                        self.active = False
                        self.outstanding = max(0, self.outstanding-len(original))
                    continue
                if not self.accepting and not self.fragments:
                    return
                self.wake.clear()
                try:
                    await asyncio.wait_for(self.wake.wait(), .02 if self.fragments else None)
                except TimeoutError:
                    pass
        except asyncio.CancelledError:
            raise
        except TTSModelMismatchError:
            self.fail('model_mismatch')
        except LiveTTSError as exc:
            self.fail(str(exc))
        except Exception:
            self.fail('synthesis_failed')
