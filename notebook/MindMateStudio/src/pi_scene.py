"""Pi scene trials over the authenticated public gateway.

The existing camera remains the sole hardware owner. This module keeps only
three fresh photos in memory, never writes images, and never starts speech.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
from urllib.parse import quote, urlsplit
from uuid import uuid4

import httpx

from proactive.intent_protocol import unique_pairs
from proactive.pi_judgement import FREQUENCIES, JHJPolicy, YSI35Policy
from proactive.ysi_score import validate_v35_result


POLICIES = {'v3_5': YSI35Policy, 'j': JHJPolicy}


def number(value, *, minimum=0):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and value >= minimum
    except OverflowError:
        return False


def integer(value, *, minimum=0):
    return type(value) is int and value >= minimum


def finite_json(value):
    if value is None or type(value) in (str, bool):
        return True
    if type(value) in (float, int):
        return number(value, minimum=-math.inf)
    if isinstance(value, list):
        return all(finite_json(v) for v in value)
    if isinstance(value, dict):
        return all(isinstance(k, str) and finite_json(v) for k, v in value.items())
    return False


def validate_response(data, request_id, frames, *, variant='j'):
    """Bind camera timestamps and the requested policy to the returned trial."""
    optional_times = ('generation_s', 'preprocess_s', 'postprocess_s')
    required_times = ('setup_s', 'decode_s', 'server_s')
    required = {'schema', 'request_id', 'variant', 'observed_at', 'frame_count',
                'valid', 'allowed', 'now', 'prediction', 'error', 'input_tokens',
                'output_tokens', 'run_index', 'server_instance', 'model_loaded_for_request',
                'config', 'ysi_ref', 'reminder_enabled', 'prompt_sha256',
                *optional_times, *required_times}
    if not isinstance(data, dict) or not finite_json(data) or not required.issubset(data):
        raise ValueError('invalid benchmark response')
    if (type(data['schema']) is not int or data['schema'] != 1
            or data['request_id'] != request_id or variant not in POLICIES or data['variant'] != variant
            or not number(data['observed_at']) or data['observed_at'] != frames[-1]['timestamp']
            or not integer(data['frame_count']) or data['frame_count'] != 3):
        raise ValueError('benchmark response mismatch')
    if type(data['valid']) is not bool or not isinstance(data['now'], str):
        raise ValueError('invalid benchmark verdict')
    if data['valid']:
        if (type(data['allowed']) is not bool or data['error'] is not None
                or not data['now'].strip() or not isinstance(data['prediction'], dict)):
            raise ValueError('inconsistent benchmark verdict')
    elif (data['allowed'] is not None
          or data['error'] not in ('invalid_model_output', 'output_limit', 'inference_error')
          or (data['prediction'] is not None and not isinstance(data['prediction'], dict))):
        raise ValueError('inconsistent benchmark error')
    if any(not number(data[k]) for k in required_times):
        raise ValueError('invalid benchmark timing')
    if any(data[k] is not None and not number(data[k]) for k in optional_times):
        raise ValueError('invalid benchmark timing')
    if any(data[k] is not None and not integer(data[k]) for k in ('input_tokens', 'output_tokens')):
        raise ValueError('invalid benchmark token count')
    if (not integer(data['run_index'], minimum=1)
            or not isinstance(data['server_instance'], str) or not data['server_instance'].strip()
            or type(data['model_loaded_for_request']) is not bool
            or data['reminder_enabled'] is not False
            or not isinstance(data['ysi_ref'], str) or not data['ysi_ref'].strip()):
        raise ValueError('invalid benchmark metadata')
    digest = data['prompt_sha256']
    if digest is not None and (not isinstance(digest, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', digest)):
        raise ValueError('invalid benchmark hash')
    optional = {'request_prompt_sha256', 'issues', 'execution_backend', 'relay_s'}.intersection(data)
    if 'execution_backend' in optional and data['execution_backend'] != 'notebook':
        raise ValueError('invalid execution backend')
    if 'relay_s' in optional and not number(data['relay_s']):
        raise ValueError('invalid relay timing')
    if 'request_prompt_sha256' in optional:
        digest = data['request_prompt_sha256']
        if ((digest is None and data['valid']) or (digest is not None and
                (not isinstance(digest, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', digest)))):
            raise ValueError('invalid request hash')
    if 'issues' in optional and (not isinstance(data['issues'], list) or len(data['issues']) > 64
            or any(not isinstance(s, str) or not s.strip() or len(s) > 2000 for s in data['issues'])):
        raise ValueError('invalid issues')
    config = data['config']
    if not isinstance(config, dict) or any(
            not isinstance(config.get(k), str) or not config[k].strip()
            for k in ('prompt_id', 'language', 'verdict_basis')) or any(
            not integer(config.get(k), minimum=1) for k in ('max_pixels', 'max_new_tokens')):
        raise ValueError('invalid benchmark configuration')
    if variant == 'v3_5':
        if data['valid']:
            validate_v35_result(data)
        optional.update({'raw', 'score', 'raw_decision'}.intersection(data))
    return {key: data[key] for key in required | optional}


class PiBenchmarkClient:
    def __init__(self, config, *, variant=None, client_factory=httpx.AsyncClient):
        self.variant = os.environ.get('MINDMATE_PI_SCENE_VARIANT', 'v3_5') if variant is None else variant
        if self.variant not in POLICIES:
            raise ValueError('invalid Pi scene variant')
        url = config.memory_server_url
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password
                or parsed.query or parsed.fragment or not config.memory_user_id or not config.memory_api_key):
            raise ValueError('public benchmark configuration required')
        self.url = url.rstrip('/') + '/users/' + quote(config.memory_user_id, safe='') + '/inference/vlm/v1/benchmark'
        self.headers = {'X-API-Key': config.memory_api_key, 'User-Agent': 'MindMate-Pi/1.0'}
        self.client_factory = client_factory

    async def infer(self, frames):
        if len(frames) != 3 or any(not number(f.get('timestamp')) or not isinstance(f.get('jpeg'), str)
                or not 1 <= len(f['jpeg']) <= 800000 for f in frames):
            raise ValueError('invalid benchmark frames')
        if any(abs(f['timestamp'] - frames[0]['timestamp'] - i * 5) > .250001 for i, f in enumerate(frames)):
            raise ValueError('invalid capture spacing')
        rid = str(uuid4())
        body = dict(request_id=rid, variant=self.variant,
                    frames=[dict(timestamp=f['timestamp'], jpeg=f['jpeg']) for f in frames])
        async with self.client_factory(timeout=90, follow_redirects=False) as client:
            async with client.stream('POST', self.url, headers=self.headers, json=body) as response:
                response.raise_for_status()
                raw = bytearray()
                async for part in response.aiter_bytes():
                    raw.extend(part)
                    if len(raw) > 2 * 1024 * 1024:
                        raise ValueError('benchmark response too large')
        return validate_response(json.loads(raw, object_pairs_hook=unique_pairs), rid, frames,
                                 variant=self.variant)


class PiSceneAnalysis:
    COLLECTION_TIMEOUT = 20.0
    FRESH_SECONDS = 20.0

    def __init__(self, config, ui, *, clock=time.monotonic, client=None):
        self.ui, self.clock = ui, clock
        self.client = client or PiBenchmarkClient(config)
        frequency = ui.state.get('proactive_frequency', 'high')
        self.policy = POLICIES[self.client.variant](frequency if frequency in FREQUENCIES else 'high')
        self.work = None
        self.closed = False
        self.collecting = False
        self.camera = None
        self.started_at = 0.0
        self.frames = []
        self.generation = self.number = 0
        self.result = None
        self.result_at = None
        self.status, self.notice = 'idle', ''
        self._publish()

    @property
    def busy(self):
        return self.work is not None and not self.work.done()

    @property
    def needs_camera(self):
        return not self.closed and (self.collecting or self.busy)

    def _invalidate(self, reason, *, reset_policy=True):
        self.generation += 1
        self.collecting = False
        self.frames.clear()
        self.result = self.result_at = self.camera = None
        if reset_policy:
            self.policy.reset(reason)

    async def cancel(self, reason='conversation_started'):
        # Do not release request ownership while the remote GPU job may still run.
        self._invalidate(reason)
        self.status = 'draining' if self.busy else 'cancelled'
        self.notice = '이전 분석 종료 대기' if self.busy else '분석 취소'
        self._publish()

    async def close(self):
        self.closed = True
        await self.cancel('app_closed')
        if self.work is not None:
            await asyncio.gather(self.work, return_exceptions=True)
        self.work = None

    def _publish(self):
        age = self.clock() - self.result_at if self.result_at is not None else None
        fresh = age is not None and 0 <= age <= self.FRESH_SECONDS
        judgement = self.policy.snapshot()
        ready = (not self.collecting and not self.busy and fresh and self.result is not None
                 and self.result['valid'] and self.result['allowed'] is True
                 and judgement['condition_met'])
        reason = ('분석 완료 대기' if self.collecting or self.busy else
                  '최신 관측 필요' if not fresh else
                  '판단 오류' if not self.result['valid'] else
                  judgement['hold'] if judgement.get('hold') else
                  '사진 조건 미충족' if self.result['allowed'] is not True else
                  '연속 조건 대기' if not ready else '조건 충족 · 자동 발화 꺼짐')
        extra = {}
        if getattr(self.ui, 'studio', False) is True:
            # Keep the model's visible cue separate from the host's decision reason.
            prediction = self.result.get('prediction') if self.result and self.result['valid'] else None
            prediction = prediction if isinstance(prediction, dict) else {}
            extra = dict(studio_evidence=prediction.get('reason', ''),
                         studio_intent=prediction.get('intent', ''))
        self.ui.update(scene_status=self.status, scene_notice=self.notice, proactive_method=judgement['policy'],
            scene_judgement=dict(judgement, action_ready=bool(ready), reason=reason,
                                 age_s=round(age, 1) if age is not None else None),
            scene_progress=dict(count=len(self.frames), target=3,
                seconds=round(max(0, self.clock() - self.frames[0]['captured_at']), 1) if self.frames else 0),
            scene_observation=self.result['now'] if self.result else '', scene_auto=False, **extra)

    def _finish_error(self, notice):
        self.collecting = False
        self.frames.clear()
        self.result = self.result_at = None
        self.status, self.notice = 'error', notice
        self.policy.record(self.number, error=notice, completed_at=time.time())

    async def tick(self, camera):
        if self.closed:
            return
        frequency = self.ui.state.get('proactive_frequency', 'high')
        if frequency in FREQUENCIES and frequency != self.policy.frequency:
            self._invalidate('frequency_changed', reset_policy=False)
            self.policy.set_frequency(frequency)
            self.status, self.notice = ('draining', '이전 분석 종료 대기') if self.busy else ('idle', '')
        requested = self.ui.take_scene_request()
        if self.ui.state.get('mode', 'idle') != 'idle':
            if self.collecting or self.result is not None:
                await self.cancel('conversation_started')
            return
        if self.work is not None and self.work.done():
            self.work.result()  # _infer translates expected failures; no silent task errors.
            self.work = None
            if self.status == 'draining':
                self.status, self.notice = 'cancelled', '분석 취소'
        if (self.busy or self.result is not None) and self.camera is not None and camera is not None:
            if camera is not self.camera or getattr(camera, 'error', None):
                await self.cancel('camera_changed' if camera is not self.camera else 'camera_error')
                self.notice = '카메라 연결 변경 · 다시 시도'
        if requested and not self.collecting and not self.busy:
            self.generation += 1
            self.number += 1
            self.started_at = self.clock()
            self.collecting = True
            self.frames.clear()
            self.result = self.result_at = None
            self.camera = camera
            self.status, self.notice = 'collecting', '사진 수집 중'
        if self.collecting:
            now = self.clock()
            if now - self.started_at > self.COLLECTION_TIMEOUT:
                self._finish_error('카메라 수집 시간 초과')
            elif camera is None:
                pass  # The idle loop creates the camera after needs_camera becomes true.
            elif getattr(camera, 'error', None):
                self._finish_error('카메라 연결 실패')
            elif self.camera is not None and camera is not self.camera:
                await self.cancel('camera_changed')
            else:
                self.camera = camera
                # Snapshot the shared buffer; never acquire or record the camera here.
                with camera.frame_lock:
                    candidates = [dict(f) for f in camera.frames if self.started_at < f['captured_at'] <= now]
                if not self._collect(candidates, now):
                    self._finish_error('새 사진 수집 실패 · 다시 시도')
                elif len(self.frames) == 3:
                    self.collecting = False
                    self.status, self.notice = 'analyzing', '분석 중'
                    self.work = asyncio.create_task(self._infer(list(self.frames), self.generation))
        self._publish()

    def _collect(self, candidates, now):
        candidates.sort(key=lambda f: f['captured_at'])
        if not candidates:
            return True
        if now - candidates[-1]['captured_at'] > 2:
            return False
        if not self.frames:
            self.frames.append(candidates[0])
        while len(self.frames) < 3:
            target = self.frames[0]['captured_at'] + 5 * len(self.frames)
            choices = [f for f in candidates if f['captured_at'] > self.frames[-1]['captured_at']]
            nearest = min(choices, key=lambda f: abs(f['captured_at'] - target)) if choices else None
            if nearest and abs(nearest['captured_at'] - target) <= .25:
                self.frames.append(nearest)
            elif candidates[-1]['captured_at'] > target + .25:
                return False
            else:
                break
        return True

    async def _infer(self, frames, generation):
        try:
            result = await self.client.infer(frames)
            if generation != self.generation or self.closed:
                return
            self.result, self.result_at = result, frames[-1]['captured_at']
            self.status = 'complete' if result['valid'] else 'error'
            self.notice = '분석 완료' if result['valid'] else '판단 결과 오류'
            self.policy.record(self.number, allowed=result['allowed'], error=result['error'],
                               prediction=result.get('prediction'), completed_at=time.time())
        except Exception as exc:
            if generation != self.generation or self.closed:
                return
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 503:
                notice = '분석 서버 연결 안 됨 또는 사용 중'
            elif isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (401, 403):
                notice = '분석 서버 인증 실패'
            else:
                notice = '분석 응답 오류' if isinstance(exc, ValueError) else '분석 서버 연결 실패'
            self._finish_error(notice)
        finally:
            # Request photo references die here; the preview buffer is owned elsewhere.
            frames.clear()
            if generation == self.generation:
                self.frames.clear()
