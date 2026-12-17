"""One manual V3.5 camera observation. Never drives the simulated reminder gate."""
import asyncio
import time

import httpx

from proactive.ysi_score import FREQUENCY_LEVELS, evaluate_frequency


def _client(config):
    # Use the same authenticated, bounded gateway and response validation as the Pi.
    from pi_scene import PiBenchmarkClient
    return PiBenchmarkClient(config, variant='v3_5')


class SceneTrial:
    def __init__(self, desk, *, clock=time.monotonic, client_factory=_client):
        self.desk = desk
        self.clock = clock
        self.client_factory = client_factory
        self.task = None
        self.state = {'phase': 'idle'}
        self.sent = None

    @property
    def busy(self):
        return self.task is not None and not self.task.done()

    def snapshot(self):
        data = dict(self.state)
        if data['phase'] == 'analyzing':
            data['roundtrip_s'] = round(self.clock() - self.sent, 1)
        return data

    def _available(self, camera):
        d = self.desk
        return (d.viewers and not d.active and not d.camera_changing and d.config_ready
                and d.camera_source == 'real' and d.gesture is camera and not camera.error)

    def start(self):
        camera = self.desk.gesture
        if self.busy or not self._available(camera) or self.desk.preview_frame() is None:
            raise ValueError('Camera must be ready and idle')
        state = self.state = dict(phase='collecting', count=0, collection_s=0)
        self.task = asyncio.create_task(self._run(camera, state, self.clock()))

    def reset(self):
        # Invalidate immediately, including on a quick return from a voice session.
        # Let an HTTP request already in progress finish before accepting another.
        if self.busy and self.state['phase'] in ('analyzing', 'draining'):
            self.state = dict(phase='draining')
        else:
            self.state = dict(phase='idle')
            if self.busy:
                self.task.cancel()

    async def close(self):
        self.reset()
        if self.task is not None:
            await asyncio.gather(self.task, return_exceptions=True)

    async def _run(self, camera, state, since):
        try:
            frames = []
            while len(frames) < 3:
                if self.state is not state or not self._available(camera):
                    state.update(phase='idle')
                    return
                now = self.clock()
                fresh = camera.frames_after(since)
                if now - since > 16 or (fresh and now - fresh[-1]['captured_at'] > 2):
                    state.update(phase='error', message='카메라 영상 끊김 · 다시 시도')
                    return
                if fresh:
                    if not frames:
                        frames.append(fresh[0])
                    first = frames[0]['captured_at']
                    target = first + 5 * len(frames)
                    # Choose actual frames only. Both 5 s and 10 s are relative
                    # to the first picture, so timing errors cannot accumulate.
                    if fresh[-1]['captured_at'] >= target:
                        nearest = min(fresh, key=lambda f: abs(f['captured_at'] - target))
                        if abs(nearest['captured_at'] - target) > .25:
                            state.update(phase='error', message='사진 간격 오류 · 다시 시도')
                            return
                        frames.append(nearest)
                    state.update(count=len(frames), collection_s=round(min(10, now - first), 1))
                if len(frames) < 3:
                    await asyncio.sleep(.08)

            # Never send a buffered round after a long suspend or a dropped frame.
            self.sent = self.clock()
            if not 0 <= self.sent - frames[-1]['captured_at'] <= 2:
                state.update(phase='error', message='사진 유효시간 초과 · 다시 시도')
                return
            state.update(phase='analyzing', collection_s=frames[-1]['captured_at'] - first)
            client = self.client_factory(self.desk._config)
            data = await client.infer(frames)
            if self.state is not state or not self._available(camera):
                state.update(phase='idle')
                return
            state.update(roundtrip_s=self.clock() - self.sent)
            if not data['valid']:
                state.update(phase='error', message='분석 결과 확인 불가 · 다시 시도')
                return
            pred = data['prediction']
            levels = {}
            for frequency in FREQUENCY_LEVELS:
                verdict = evaluate_frequency(pred['score'], pred['attention'], frequency,
                    block_reason='관측 설명 길이 오류' if 'length_contract' in data['issues'] else None)
                levels[frequency] = dict(threshold=verdict.threshold,
                    allowed=data['allowed'] and verdict.allowed, reason=verdict.reason)
            state.update(phase='done', result=dict(now=pred['now'], score=pred['score'],
                attention=pred['attention'], generation_s=data['generation_s'], levels=levels))
            self.desk.record('VLM', 'YSI V3.5 분석 완료')
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            reason = {401:'계정 인증 실패', 403:'분석 권한 확인 필요',
                      422:'사진 간격 또는 서버 버전 확인 필요', 503:'VLM 연결 대기 또는 사용 중'}
            state.update(phase='error', message=reason.get(status, '분석 서버 오류'))
        except (httpx.HTTPError, OSError, TimeoutError):
            state.update(phase='error', message='분석 서버 연결 실패')
        except Exception:
            # Do not put request bodies, URLs, API keys or model output in logs.
            state.update(phase='error', message='사진 또는 분석 응답 확인 필요')
        finally:
            if self.state['phase'] == 'draining':
                self.state = dict(phase='idle')
