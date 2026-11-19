"""Notebook-only observation loop. It never claims a task or starts speech."""
import asyncio
import math
import time
from urllib.parse import quote

from proactive.client import VLMClient
from pc_test_app.photo_round import PhotoRound


def elapsed_seconds(start, end):
    if start is None or not math.isfinite(start) or not math.isfinite(end) or end < start:
        return None
    return round(end-start, 1)


class SceneAnalysis:
    INTERVAL = 10.0
    MAX_BACKOFF = 120.0
    FRESH_SECONDS = 20.0

    def __init__(self, desk, *, clock=time.monotonic):
        self.desk = desk
        self.clock = clock
        self.enabled = True
        self.loop_task = None
        self.work = None
        self.generation = 0
        self.work_generation = None
        self.result = None
        self.error = ''
        self.result_at = None
        self.completed_at = None
        self.request_started_at = None
        self.result_duration_s = None
        self.result_valid = False
        self.next_at = 0.0
        self.failures = 0
        self.closed = False
        self.photo_round = None
        self.round_serial = 0
        self.manual_pending = False

    @property
    def busy(self):
        return self.work is not None and not self.work.done()

    def start(self):
        if self.loop_task is None or self.loop_task.done():
            self.loop_task = asyncio.create_task(self._loop())

    def invalidate(self, *, clear=False):
        # urllib runs in a thread. Cancelling its await does NOT cancel server GPU
        # work, so retain the single-flight slot until the HTTP call really ends.
        self.generation += 1
        self.result_valid = False
        self.photo_round = None
        self.manual_pending = False
        if clear:
            self.result = None
            self.result_at = self.completed_at = None
            self.result_duration_s = None
            self.error = ''

    def set_enabled(self, enabled):
        if self.enabled != enabled:
            self.enabled = enabled
            self.invalidate()

    def eligible(self):
        return (not self.closed and self.desk.viewers > 0 and not self.desk.active
                and self.desk.camera_source == 'real' and self.desk._config is not None
                and not self.desk.gesture.error and self.desk.preview_frame() is not None)

    async def _loop(self):
        while not self.closed:
            self.tick()
            await asyncio.sleep(.2)

    def tick(self):
        if self.busy:
            return
        if not self.eligible() or not (self.enabled or self.manual_pending):
            self.photo_round = None
            return
        now = self.clock()
        # During error backoff, collect only the final ten seconds before retry.
        if now < self.next_at-self.INTERVAL:
            return
        if self.photo_round is None:
            self.begin_round(now)
        if not self.photo_round.update(self.desk.gesture.frames_after(self.photo_round.since), now):
            self.begin_round(now)
            return
        if len(self.photo_round.frames) == 3 and now >= self.next_at:
            self.manual_pending = False
            self.submit(list(self.photo_round.frames))

    def begin_round(self, now):
        self.round_serial += 1
        self.photo_round = PhotoRound(now, self.round_serial)

    def request_now(self):
        if not self.eligible():
            raise ValueError('카메라를 켜고 대기 상태에서 분석해 주세요.')
        if self.busy or self.clock() < self.next_at:
            raise ValueError('이전 요청 완료와 다음 분석 대기를 마친 뒤 다시 시도해 주세요.')
        if self.photo_round is not None:
            raise ValueError('사진 수집 중입니다.')
        self.manual_pending = True
        self.begin_round(self.clock())

    def submit(self, frames):
        self.error = ''
        self.work_generation = self.generation
        self.request_started_at = self.clock()
        self.work = asyncio.create_task(self._infer(frames, self.desk.gesture, self.generation,
                                                  self.request_started_at))

    async def _infer(self, frames, camera, generation, started_at):
        c = self.desk._config
        url = c.memory_server_url.rstrip('/') + '/users/' + quote(c.memory_user_id, safe='') + '/inference/vlm'
        failed = False
        try:
            result = await VLMClient(url, api_key=c.memory_api_key).infer(frames)
            received_at = self.clock()
            if generation == self.generation and self.eligible() and self.desk.gesture is camera:
                self.result = result
                self.result_duration_s = elapsed_seconds(started_at, received_at)
                self.result_at = frames[-1]['captured_at']
                self.completed_at = time.time()
                self.result_valid = True
                self.desk.record('VLM', '장면 분석 완료 · 기회 신호만 표시, 일정 알림 없음')
        except Exception as exc:
            failed = True
            if generation == self.generation and self.desk.gesture is camera and not self.closed:
                self.error = f'영상 분석 실패 ({type(exc).__name__}) · 판단 불가, 자동 재시도 대기'
                self.result_valid = False
                self.desk.record('VLM', f'장면 분석 연결/응답 오류 ({type(exc).__name__})')
        finally:
            self.request_started_at = None
            self.failures = min(self.failures + 1, 4) if failed else 0
            delay = min(self.MAX_BACKOFF, self.INTERVAL * 2**self.failures)
            self.next_at = self.clock() + delay
            self.photo_round = None
            if self.enabled and self.eligible() and delay == self.INTERVAL:
                self.begin_round(self.clock())

    def snapshot(self):
        now = self.clock()
        camera = self.desk.camera_source == 'real'
        collection = (self.photo_round.snapshot() if self.photo_round is not None
                      else dict(id=None, count=0, seconds=0, offsets_s=[]))
        progress = dict(count=collection['count'], seconds=collection['seconds'])
        ready = collection['count'] == 3
        draining = self.busy and self.work_generation != self.generation
        wait = max(0, math.ceil(round(self.next_at-now, 3)))
        age = max(0, round(now-self.result_at, 1)) if self.result_at is not None else None
        stale = self.result is not None and (not self.result_valid or age > self.FRESH_SECONDS
                                            or not camera or self.desk.active or not self.desk.preview_frame())
        if not camera:
            phase = 'off'
        elif self.desk.active:
            phase = 'conversation'
        elif self.desk.gesture.error:
            phase = 'camera_error'
        elif draining:
            phase = 'draining'
        elif self.busy:
            phase = 'server'
        elif not self.enabled and not self.manual_pending:
            phase = 'paused'
        elif self.desk._config is None:
            phase = 'unconfigured'
        elif self.photo_round is None and self.failures and wait:
            phase = 'backoff'
        elif not ready:
            phase = 'collecting'
        elif wait:
            phase = 'backoff' if self.failures else 'cooldown'
        else:
            phase = 'ready'
        return dict(analysis_schema=2, analysis_collection=collection,
                    analysis_auto=self.enabled, analysis_phase=phase,
                    analysis_progress=progress, analysis_wait_s=wait,
                    analysis_draining=draining, analyzing=self.busy and not draining,
                    analysis_result=self.result, analysis_error=self.error,
                    analysis_age_s=age, analysis_stale=bool(stale),
                    analysis_completed_at=self.completed_at,
                    analysis_elapsed_s=elapsed_seconds(self.request_started_at, now) if phase == 'server' else None,
                    analysis_duration_s=self.result_duration_s if self.result is not None else None,
                    camera_can_analyze=bool(self.photo_round is None and self.eligible()
                                            and not self.busy and not wait))

    async def stop_loop(self):
        if self.loop_task is not None:
            self.loop_task.cancel()
            await asyncio.gather(self.loop_task, return_exceptions=True)
            self.loop_task = None

    async def close(self):
        self.closed = True
        self.invalidate(clear=True)
        await self.stop_loop()
        if self.busy:
            # Shutdown may wait up to the bounded HTTP timeout; no replacement
            # request can be launched while the old transport is draining.
            await asyncio.shield(self.work)
