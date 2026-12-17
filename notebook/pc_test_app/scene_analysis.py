"""Explicit notebook VLM trials; preview and PIR never initiate a request."""
import asyncio
import math
import time
from uuid import uuid4
from pc_test_app.benchmark_client import BenchmarkClient, LocalBenchmarkClient, JHJ_VARIANTS, YSI_VARIANTS
from pc_test_app.photo_round import PhotoRound
from pc_test_app.test_recording import TestRecorder, utc_now
from pc_test_app.judgement_policy import JudgementPolicy, FREQUENCIES


def elapsed_seconds(start, end):
    if start is None or not math.isfinite(start) or not math.isfinite(end) or end < start:
        return None
    return round(end-start, 3)


class SceneAnalysis:
    INTERVAL = 10.0
    COLLECTION_TIMEOUT = 20.0
    FRESH_SECONDS = 20.0

    def __init__(self, desk, *, clock=time.monotonic, recorder=None):
        self.desk, self.clock = desk, clock
        self.recorder = recorder if recorder is not None else TestRecorder()
        self.enabled = False
        self.loop_task = self.work = None
        self.generation = 0
        self.work_generation = None
        self.result = None
        self.error = ''
        self.result_at = self.completed_at = self.request_started_at = None
        self.result_duration_s = None
        self.result_valid = False
        self.next_at = 0.0
        self.failures = 0
        self.closed = False
        self.photo_round = None
        self.round_serial = 0
        self.manual_pending = False
        self.variant = 'j'
        self.jhj_variant = 'j'
        self.ysi_variant = 'v3'
        self.server_target = 'pc'
        self.measurements_by_target = {'pc': {}, 'notebook': {}}
        self.test = None
        self.run_started_at = None
        self.frame_metadata = []
        self.judgement = JudgementPolicy()

    @property
    def collection_seconds(self):
        return 0.0 if self.variant == 'v1' else self.INTERVAL

    @property
    def measurements(self):
        return self.measurements_by_target[self.server_target]

    @property
    def local_available(self):
        return bool(getattr(self.desk, 'diagnostic', False)
                    and getattr(self.desk, '_local_benchmark_token', None))

    def set_server_target(self, target):
        if (not getattr(self.desk, 'diagnostic', False) or target not in ('pc', 'notebook')
                or self.desk.active or self.trial_active or self.busy):
            raise ValueError('진행 중인 테스트와 대화를 마친 뒤 분석 서버를 선택해 주세요.')
        if target == 'notebook' and not self.local_available:
            raise ValueError('노트북 서버 설정이 없습니다. 시험 서버를 준비한 뒤 앱을 다시 실행해 주세요.')
        if target == self.server_target:
            return
        self.invalidate(clear=True, reason='server_changed')
        self.server_target = target

    @property
    def frame_count(self):
        return 1 if self.variant == 'v1' else 3

    @property
    def trial_active(self):
        return self.test is not None and self.test['status'] in ('collecting', 'running')

    @property
    def busy(self):
        return self.work is not None and not self.work.done()

    def set_variant(self, variant):
        if self.desk.active or self.trial_active or self.busy:
            raise ValueError('진행 중인 테스트와 대화를 마친 뒤 측정 모드를 선택해 주세요.')
        if not self.variant_matches_policy(variant):
            raise ValueError('YSI는 V3 또는 V3.5, JHJ는 기존 측정 모드를 사용합니다.')
        if variant == self.variant:
            return
        self.invalidate(clear=True, reason='variant_changed')
        self.variant = variant
        if self.judgement.policy == 'jhj':
            self.jhj_variant = variant
        else:
            self.ysi_variant = variant

    def variant_matches_policy(self, variant):
        return ((self.judgement.policy == 'ysi' and variant in YSI_VARIANTS)
                or (self.judgement.policy == 'jhj' and variant in JHJ_VARIANTS))

    def set_judgement(self, policy, frequency):
        if (not getattr(self.desk, 'diagnostic', False) or policy not in ('jhj', 'ysi')
                or not isinstance(frequency, str) or frequency not in FREQUENCIES
                or self.desk.active or self.trial_active or self.busy):
            raise ValueError('대기 상태에서 판정 방식과 빈도를 선택해 주세요.')
        if (policy, frequency) == (self.judgement.policy, self.judgement.frequency):
            return
        self.invalidate(clear=True, reason='judgement_changed')
        if policy != self.judgement.policy:
            if policy == 'ysi':
                self.jhj_variant = self.variant
                self.variant = self.ysi_variant if self.ysi_variant in YSI_VARIANTS else 'v3'
            else:
                self.variant = self.jhj_variant if self.jhj_variant in JHJ_VARIANTS else 'j'
        self.judgement.policy, self.judgement.frequency = policy, frequency

    def start(self):
        if self.loop_task is None or self.loop_task.done():
            self.loop_task = asyncio.create_task(self._loop())

    def invalidate(self, *, clear=False, reason='context_changed', reset_policy=True):
        # Retain HTTP ownership through cancellation; this is not GPU cancellation.
        if reset_policy:
            self.judgement.reset(reason)
        if self.trial_active:
            self._finish('cancelled', error=reason)
        self.generation += 1
        self.result_valid = False
        self.photo_round = None
        self.manual_pending = False
        if clear:
            self.result = None
            self.result_at = self.completed_at = self.result_duration_s = None
            self.error = ''

    def set_enabled(self, enabled):
        if enabled:
            raise ValueError('자동 분석은 사용하지 않습니다. 테스트 1회를 눌러 주세요.')
        self.invalidate(reason='user_cancelled')

    def eligible(self):
        return (not self.closed and self.desk.viewers > 0 and not self.desk.active
                and not self.desk.hand_mode
                and self.desk.camera_source == 'real' and self.desk._config is not None
                and not self.desk.gesture.error and self.desk.preview_frame() is not None)

    async def _loop(self):
        while not self.closed:
            self.tick()
            await asyncio.sleep(.2)

    def tick(self):
        if self.desk.gesture.error and (self.judgement.recent or self.trial_active):
            self.invalidate(reason='camera_error')
        if self.busy or not self.manual_pending:
            return
        if not self.eligible():
            self._finish('error', error='camera_unavailable')
            return
        now = self.clock()
        if now-self.run_started_at > self.COLLECTION_TIMEOUT:
            self._finish('error', error='collection_timeout')
            return
        if not self.photo_round.update(self.desk.gesture.frames_after(self.photo_round.since), now):
            self._finish('error', error='collection_missed')
            return
        if len(self.photo_round.frames) == self.frame_count:
            self.submit(list(self.photo_round.frames))

    def begin_round(self, now):
        self.photo_round = PhotoRound(now, self.round_serial, single=self.variant == 'v1')

    def request_now(self, scenario=None):
        if not isinstance(scenario, str) or not scenario.strip() or len(scenario) > 200:
            raise ValueError('실제 행동을 200자 이내로 입력해 주세요.')
        if not self.eligible():
            raise ValueError('카메라를 켜고 대기 상태에서 테스트해 주세요.')
        if not self.variant_matches_policy(self.variant):
            raise ValueError('판정 방식과 측정 모드를 다시 선택해 주세요.')
        if self.busy or self.trial_active:
            raise ValueError('이전 테스트와 전송이 끝난 뒤 다시 시작해 주세요.')
        if self.recorder.pending:
            raise ValueError('저장하지 못한 기록을 다시 저장한 뒤 시작해 주세요.')
        if self.server_target == 'notebook' and not self.local_available:
            raise ValueError('노트북 서버 설정을 확인해 주세요.')
        self.invalidate(clear=True, reset_policy=False)
        self.round_serial += 1
        self.run_started_at = self.clock()
        self.frame_metadata = []
        self.test = dict(run_id=str(uuid4()), number=self.round_serial, variant=self.variant,
                         server_target=self.server_target,
                         scenario=scenario.strip(), status='collecting', started_at=utc_now(),
                         ended_at=None, collection_s=None, roundtrip_s=None, total_s=None,
                         elapsed_s=None, request_elapsed_s=None, frame_count=0, target_frame_count=self.frame_count, error=None,
                         accuracy='unrated', verdict_accuracy='unrated', notes='', saved=False)
        self.test.update(self.judgement.metadata())
        # These belong to this trial's response, not the preceding observation.
        self.test.update(score=None, effective_allowed=None)
        self.begin_round(self.run_started_at)
        # A start without a result identifies an interrupted process after a crash.
        if not self.recorder.append('start', dict(self.test)):
            self._finish('error', error='recording_error')
            return
        self.manual_pending = True

    def _frames_metadata(self, frames):
        return [dict(timestamp=f['timestamp'], offset_s=round(f['captured_at']-frames[0]['captured_at'], 3))
                for f in frames]

    def submit(self, frames):
        if not self.trial_active or not self.manual_pending or self.busy:
            raise ValueError('먼저 테스트 1회를 시작해 주세요.')
        self.manual_pending = False
        self.work_generation = self.generation
        self.request_started_at = self.clock()
        self.frame_metadata = self._frames_metadata(frames)
        self.test.update(status='running', collection_s=elapsed_seconds(self.run_started_at, self.request_started_at),
                         frame_count=len(frames))
        self.work = asyncio.create_task(self._infer(frames, self.desk.gesture, self.generation,
                                                  self.request_started_at, self.variant, self.test['server_target']))

    def _finish(self, status, *, error=None, response=None, at=None):
        if not self.trial_active:
            return
        at = self.clock() if at is None else at
        if self.test['status'] == 'collecting':
            self.test['collection_s'] = elapsed_seconds(self.run_started_at, at)
            self.frame_metadata = self._frames_metadata(self.photo_round.frames) if self.photo_round else []
        roundtrip = elapsed_seconds(self.request_started_at, at) if self.test['status'] == 'running' else None
        elapsed = elapsed_seconds(self.run_started_at, at)
        self.test.update(status=status, ended_at=utc_now(), error=error,
                         frame_count=len(self.frame_metadata), request_elapsed_s=roundtrip,
                         roundtrip_s=roundtrip if response is not None and status != 'cancelled' else None,
                         total_s=elapsed if response is not None and status != 'cancelled' else None, elapsed_s=elapsed)
        self.manual_pending = False
        self.photo_round = None
        self.error = error or ''
        if status == 'cancelled':
            if self.judgement.epoch == self.test['policy_epoch']:
                self.judgement.reset(error or 'cancelled')
            # Keep the cancelled trial's original policy context, not the next epoch.
            self.test['policy_reset'] = dict(self.judgement.metadata(), reason=error)
        else:
            self.test.update(self.judgement.record(self.test, response))
        data = {k: v for k, v in self.test.items() if k != 'saved'}
        data.update(frames=self.frame_metadata, response=response,
                    timing_end='response' if response is not None and status != 'cancelled' else 'termination')
        self.test['saved'] = self.recorder.append('result', data)

    async def _infer(self, frames, camera, generation, started_at, variant, server_target):
        c = self.desk._config
        try:
            client = (LocalBenchmarkClient(self.desk._local_benchmark_token) if server_target == 'notebook'
                      else BenchmarkClient(c.memory_server_url, c.memory_user_id, c.memory_api_key))
            result = await client.infer(frames, variant)
            received_at = self.clock()
            if generation == self.generation and self.trial_active:
                if not self.eligible() or self.desk.gesture is not camera:
                    self.invalidate(reason='context_changed')
                    return
                self.result = result
                self.result_duration_s = elapsed_seconds(started_at, received_at)
                self.result_at = frames[-1]['captured_at']
                self.completed_at = time.time()
                self.result_valid = result['valid']
                self._finish('completed' if result['valid'] else 'error',
                             error=result['error'], response=result, at=received_at)
                self.measurements_by_target[server_target][variant] = dict(variant=variant, server_target=server_target,
                    valid=result['valid'], allowed=result['allowed'],
                    error=result['error'], generation_s=result['generation_s'], server_s=result['server_s'],
                    roundtrip_s=self.result_duration_s, collection_s=self.test['collection_s'],
                    total_s=self.test['total_s'], run_index=result['run_index'])
                # The route is selected locally; execution identity comes only from the response.
                self.measurements_by_target[server_target][variant].update(
                    {key: result[key] for key in ('execution_backend', 'relay_s') if key in result})
                self.measurements_by_target[server_target][variant].update(
                    {key: self.test[key] for key in ('judgement_schema', 'policy', 'frequency', 'policy_epoch',
                                                    'effective_allowed', 'score', 'threshold')})
                label = {'v2_legacy': 'V2 이전', 'v3_5': 'V3.5'}.get(variant, variant.upper())
                self.desk.record('VLM', f'{label} 테스트 {self.test["number"]} 종료')
        except asyncio.CancelledError:
            if generation == self.generation:
                self._finish('cancelled', error='request_cancelled')
            raise
        except Exception as exc:
            if generation == self.generation and self.trial_active:
                error = 'response_error' if isinstance(exc, ValueError) else 'transport_error'
                self.result = None
                self.result_duration_s = None
                self.result_valid = False
                self._finish('error', error=error)
                self.measurements_by_target[server_target][variant] = dict(variant=variant, server_target=server_target,
                    valid=False, allowed=None,
                    error=error, generation_s=None, server_s=None,
                    roundtrip_s=self.test['roundtrip_s'], collection_s=self.test['collection_s'],
                    total_s=self.test['total_s'], run_index=None)
                self.measurements_by_target[server_target][variant].update(
                    {key: self.test[key] for key in ('judgement_schema', 'policy', 'frequency', 'policy_epoch',
                                                    'effective_allowed', 'score', 'threshold')})
                self.desk.record('VLM', f'테스트 연결/응답 오류 ({type(exc).__name__})')
        finally:
            self.request_started_at = None

    def review(self, run_id, accuracy, verdict_accuracy, notes):
        values = ('unrated', 'correct', 'partial', 'incorrect')
        if (self.test is None or run_id != self.test['run_id'] or self.trial_active
                or accuracy not in values or verdict_accuracy not in values
                or not isinstance(notes, str) or len(notes) > 2000):
            raise ValueError('완료한 회차와 평가 내용을 확인해 주세요.')
        if self.recorder.pending:
            raise ValueError('이전 기록을 다시 저장한 뒤 평가해 주세요.')
        data = dict(run_id=run_id, accuracy=accuracy, verdict_accuracy=verdict_accuracy, notes=notes)
        data.update({key: self.test[key] for key in ('policy', 'frequency', 'required', 'policy_epoch',
                                                    'policy_round', 'streak', 'condition_met', 'judgement_schema',
                                                    'effective_allowed', 'score', 'threshold')})
        saved = self.recorder.append('review', data)
        self.test.update(accuracy=accuracy, verdict_accuracy=verdict_accuracy, notes=notes, saved=saved)

    def retry_recording(self):
        saved = self.recorder.flush()
        if self.test is not None:
            self.test['saved'] = saved and not self.trial_active

    def action_gate(self):
        """Final scene gate only; callers still enforce time, PIR and task checks."""
        if self.busy or self.trial_active:
            return '분석 완료 대기'
        if not self.eligible():
            return '상황 판단 카메라 대기'
        age = self.clock() - self.result_at if self.result_at is not None else None
        if (not self.result_valid or age is None or not 0 <= age <= self.FRESH_SECONDS):
            return '최신 관측 필요'
        if not self.result or self.result.get('allowed') is not True:
            return '사진 판정 조건 미충족'
        if self.judgement.policy == 'ysi':
            if self.variant not in YSI_VARIANTS or self.result.get('variant') != self.variant:
                return '선택한 YSI 버전의 관측 필요'
            if self.judgement.effective_allowed is not True:
                return 'YSI 점수 조건 미충족'
        if not self.judgement.metadata()['condition_met']:
            return 'JHJ 연속 조건 대기'
        return None

    def snapshot(self):
        now = self.clock()
        camera = self.desk.camera_source == 'real'
        collection = (self.photo_round.snapshot() if self.photo_round is not None
                      else dict(id=None, count=0, seconds=0, offsets_s=[]))
        draining = self.busy and self.work_generation != self.generation
        age = max(0, round(now-self.result_at, 1)) if self.result_at is not None else None
        stale = self.result is not None and (not self.result_valid or age > self.FRESH_SECONDS
                                            or not camera or self.desk.active or not self.desk.preview_frame())
        if not camera:
            phase = 'off'
        elif self.desk.active:
            phase = 'conversation'
        elif self.desk.hand_mode:
            phase = 'hand_test'
        elif draining:
            phase = 'draining'
        elif self.desk.gesture.error:
            phase = 'camera_error'
        elif self.busy:
            phase = 'server'
        elif self.desk._config is None:
            phase = 'unconfigured'
        elif self.manual_pending:
            phase = 'collecting'
        else:
            phase = 'paused'
        return dict(analysis_schema=5, analysis_collection=collection,
                    analysis_judgement=dict(self.judgement.snapshot(), action_ready=self.action_gate() is None,
                                            action_gate_reason=self.action_gate()),
                    analysis_server_target=self.server_target, analysis_local_available=self.local_available,
                    analysis_variant=self.variant, analysis_frame_count=self.frame_count,
                    analysis_measurements=dict(self.measurements),
                    analysis_auto=False, analysis_phase=phase,
                    analysis_progress=dict(count=collection['count'], seconds=collection['seconds']),
                    analysis_wait_s=0, analysis_draining=draining, analyzing=self.busy and not draining,
                    analysis_result=self.result, analysis_error=self.error,
                    analysis_age_s=age, analysis_stale=bool(stale), analysis_completed_at=self.completed_at,
                    analysis_elapsed_s=elapsed_seconds(self.request_started_at, now) if phase == 'server' else None,
                    analysis_total_elapsed_s=elapsed_seconds(self.run_started_at, now) if self.trial_active else None,
                    analysis_duration_s=self.result_duration_s if self.result is not None else None,
                    analysis_test=dict(self.test) if self.test else None,
                    analysis_recording=self.recorder.snapshot(),
                    camera_can_analyze=bool(self.eligible() and not self.busy and not self.trial_active
                                            and not self.recorder.pending))

    async def stop_loop(self):
        if self.loop_task is not None:
            self.loop_task.cancel()
            await asyncio.gather(self.loop_task, return_exceptions=True)
            self.loop_task = None

    async def close(self):
        self.closed = True
        self.invalidate(clear=True, reason='app_closed')
        await self.stop_loop()
        if self.busy:
            await asyncio.shield(self.work)
        self.recorder.flush()
