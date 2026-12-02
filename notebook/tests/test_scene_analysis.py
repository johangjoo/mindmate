import asyncio
import io
import json
import queue
from pathlib import Path
import sys
import subprocess
import threading
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from gesture.worker import HandControl, HandInference
from gesture_input import GestureInput
from pc_test_app.backend import Desk
from pc_test_app.test_recording import TestRecorder
from pc_test_app.camera import DeskCamera
from proactive.client import VLMClient
from pc_test_app.server import create_app
from fastapi.testclient import TestClient


def prediction(**changes):
    return dict(past='routine activity', now='routine activity', intent='CONTINUING_ACTIVITY',
                attention='CASUAL', decision='ASK_PERMISSION', reason='routine activity visible',
                person_count=1, **changes)


def benchmark_prediction(**changes):
    return dict(variant='j', valid=True, error=None, generation_s=1.0, server_s=1.5,
                run_index=1, now='routine activity', **changes)


class HandModeTests(unittest.TestCase):
    def test_scene_mode_never_loads_model_or_calls_inference(self):
        processor = Mock()
        processor.process_rgb.return_value = {'landmarks': [1], 'stop': {'detected': True}}
        factory = Mock(return_value=processor)
        hands = HandInference(factory)
        with patch('gesture.worker.time.monotonic', return_value=10):
            for _ in range(20):
                self.assertEqual(hands.process('frame', 10, False, 0), (False, False, False))
            factory.assert_not_called()
            self.assertEqual(hands.frames, 0)
            self.assertFalse(hands.process('frame', 10, True, 1)[2])
        for at in (10.2, 10.5, 10.8, 10.99):
            with patch('gesture.worker.time.monotonic', return_value=at):
                self.assertFalse(hands.process('frame', at, True, 1)[2])
        with patch('gesture.worker.time.monotonic', return_value=11):
            self.assertTrue(hands.process('frame', 11, True, 1)[2])
        hands.process('frame', 11.1, False, 2)
        processor.close.assert_called_once()
        self.assertEqual(processor.process_rgb.call_count, 6)
        with patch('gesture.worker.time.monotonic', return_value=11.2):
            self.assertFalse(hands.process('frame', 11.2, True, 3)[2])
        self.assertEqual(factory.call_count, 2)
        hands.close()

    def test_one_second_hold_one_shot_and_release_rearm(self):
        processor = Mock()
        hands = HandInference(lambda: processor)
        self.addCleanup(hands.close)
        frame = object()

        def sample(at, opened=True):
            processor.process_rgb.return_value = {'landmarks': [1], 'stop': {'detected': opened}}
            with patch('gesture.worker.time.monotonic', return_value=at):
                result = hands.process(frame, at, True, 1)
            self.assertIs(processor.process_rgb.call_args.args[0], frame)
            self.assertEqual(processor.process_rgb.call_args.args[1], int(at * 1000))
            return result[2]

        for at in (10, 10.25, 10.5, 10.75, 10.99):
            self.assertFalse(sample(at))
        self.assertTrue(sample(11))
        for at in (11.25, 11.5, 11.75, 12):
            self.assertFalse(sample(at))
        for at in (12.1, 12.3, 12.51):
            self.assertFalse(sample(at, False))
        for at in (12.75, 13, 13.25, 13.5, 13.74):
            self.assertFalse(sample(at))
        self.assertTrue(sample(13.75))
        self.assertFalse(sample(14))

    def test_off_on_epoch_clears_partial_hold_and_latch(self):
        for first_hold in ((10, 10.4, 10.8), (10, 10.5, 11)):
            with self.subTest(first_hold=first_hold):
                processor = Mock()
                processor.process_rgb.return_value = {'landmarks': [1], 'stop': {'detected': True}}
                factory = Mock(return_value=processor)
                hands = HandInference(factory)
                self.addCleanup(hands.close)
                for at in first_hold:
                    with patch('gesture.worker.time.monotonic', return_value=at):
                        self.assertEqual(hands.process('frame', at, True, 1)[2], at == 11)
                hands.process('frame', 11.1, False, 2)
                processor.close.assert_called_once()
                for at in (11.2, 11.5, 11.8, 12.19):
                    with patch('gesture.worker.time.monotonic', return_value=at):
                        self.assertFalse(hands.process('frame', at, True, 3)[2])
                with patch('gesture.worker.time.monotonic', return_value=12.21):
                    self.assertTrue(hands.process('frame', 12.21, True, 3)[2])
                self.assertEqual(factory.call_count, 2)

    def test_worker_gap_over_half_second_restarts_hold(self):
        processor = Mock()
        processor.process_rgb.return_value = {'landmarks': [1], 'stop': {'detected': True}}
        hands = HandInference(lambda: processor)
        self.addCleanup(hands.close)
        for at in (10, 10.5, 11.01, 11.5, 12):
            with patch('gesture.worker.time.monotonic', return_value=at):
                self.assertFalse(hands.process('frame', at, True, 1)[2])
        with patch('gesture.worker.time.monotonic', return_value=12.02):
            self.assertTrue(hands.process('frame', 12.02, True, 1)[2])

    def test_stale_inference_cannot_fire_stop(self):
        processor = Mock()
        processor.process_rgb.return_value = {'landmarks': [1], 'stop': {'detected': True}}
        hands = HandInference(lambda: processor)
        self.addCleanup(hands.close)
        with patch('gesture.worker.time.monotonic', return_value=50):
            for at in (10, 10.3, 10.6, 10.9, 11, 11.3):
                self.assertFalse(hands.process('frame', at, True, 1)[2])

    def test_control_mailbox_is_latest_only_and_default_stays_on(self):
        control = HandControl()
        self.assertEqual(control.snapshot(), (True, 0))
        control.read(io.StringIO('\n'.join([
            '[]', 'null', 'garbage',
            json.dumps(dict(type='hands', enabled=False, mode_id=2)),
            json.dumps(dict(type='hands', enabled=True, mode_id=1)),
            json.dumps(dict(type='hands', enabled=True, mode_id=True)),
            json.dumps(dict(type='other', enabled=True, mode_id=3)),
        ])))
        self.assertEqual(control.snapshot(), (False, 2))
        self.assertTrue(GestureInput().hand_enabled)
        self.assertFalse(GestureInput().controllable)
        self.assertFalse(DeskCamera().hand_enabled)

    def test_old_epoch_and_disabled_stops_are_rejected_even_if_recent(self):
        camera = DeskCamera()
        camera.process = SimpleNamespace(stdin=io.StringIO(), stdout=None)
        with patch('gesture_input.time.monotonic', return_value=100):
            camera.set_hand_enabled(True)
        def read_events(events):
            camera._closing = True  # finite test stream is not a worker failure
            camera.process.stdout = io.StringIO('\n'.join(json.dumps(e) for e in events))
            camera._read()
            camera._closing = False
        read_events([dict(type='stop', captured_at=100.1, mode_id=0),
                     dict(type='stop', captured_at=99.9, mode_id=1)])
        self.assertTrue(camera.events.empty())
        read_events([dict(type='stop', captured_at=100.1, mode_id=1)])
        with patch('gesture_input.time.monotonic', return_value=100.2):
            self.assertTrue(camera.take_stop())
            camera.set_hand_enabled(False)
            read_events([dict(type='stop', captured_at=100.2, mode_id=2)])
            self.assertFalse(camera.take_stop())
            camera.set_hand_enabled(True)
            read_events([dict(type='stop', captured_at=100.2, mode_id=1)])
            self.assertFalse(camera.take_stop())
        self.assertEqual(len(camera.process.stdin.getvalue().splitlines()), 3)
        camera.process = None
        camera.close()

    def test_mode_pipe_failure_disables_safe_camera_state(self):
        camera = DeskCamera()
        camera.process = SimpleNamespace(stdin=Mock())
        camera.process.stdin.write.side_effect = BrokenPipeError()
        camera.set_hand_enabled(True)
        self.assertEqual(camera.display_state(), 'error')
        self.assertFalse(camera.take_stop())

    def test_control_pipe_does_not_block_native_import_and_receives_later_mode(self):
        code = """
import sys, threading, time
from gesture.worker import HandControl, control_lines
c = HandControl(False)
threading.Thread(target=c.read, args=(control_lines(sys.stdin),), daemon=True).start()
import numpy
print('ready', flush=True)
while c.snapshot() != (True, 1):
    time.sleep(.01)
print('enabled', flush=True)
"""
        p = subprocess.Popen([sys.executable, '-u', '-c', code], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        messages = queue.Queue()
        reader = threading.Thread(target=lambda: [messages.put(line.strip()) for line in p.stdout], daemon=True)
        reader.start()
        try:
            self.assertEqual(messages.get(timeout=5), 'ready')
            p.stdin.write(json.dumps(dict(type='hands', enabled=True, mode_id=1))+'\n')
            p.stdin.flush()
            self.assertEqual(messages.get(timeout=5), 'enabled')
        finally:
            if p.poll() is None:
                p.terminate()
            p.wait(timeout=5)
            reader.join(timeout=1)
            p.stdin.close()
            p.stdout.close()


class DetailedClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_validated_fields_preserved_and_allowed_gate_unchanged(self):
        frames = [{'timestamp': n, 'jpeg': 'not-used'} for n in (10, 15, 20)]
        for attention, count, decision, allowed in [
            ('CASUAL', 1, 'ASK_PERMISSION', True), ('FOCUSED', 1, 'ASK_PERMISSION', False),
            ('UNKNOWN', 1, 'WAIT', False), ('CASUAL', 0, 'ASK_PERMISSION', False),
            ('CASUAL', 2, 'ASK_PERMISSION', False), ('CASUAL', 1, 'WAIT', False)]:
            p = prediction()
            p.update(attention=attention, person_count=count, decision=decision)
            def response(url, headers, method, body, timeout):
                return dict(request_id=body['request_id'], observed_at=20,
                            policy='focus_aware', prediction=p, latency_s=1.5)
            with patch('proactive.client.request', side_effect=response):
                result = await VLMClient('https://example.test', api_key='test').infer(frames)
            self.assertEqual(result['allowed'], allowed)
            for key, value in p.items():
                self.assertEqual(result[key], value)
            self.assertEqual(result['observed_at'], 20)

    async def test_rejects_invalid_fields_correlation_and_latency(self):
        frames = [{'timestamp': n, 'jpeg': 'unused'} for n in (10, 15, 20)]
        cases = [('person_count', -1), ('person_count', True), ('person_count', 101),
                 ('past', ''), ('attention', 'invented'), ('extra', 'not allowed'),
                 ('latency_s', float('nan')), ('latency_s', -1), ('latency_s', True),
                 ('observed_at', 21), ('request_id', 'wrong'), ('policy', 'wrong'), ('prediction', [])]
        for key, value in cases:
            def response(url, headers, method, body, timeout):
                data = dict(request_id=body['request_id'], observed_at=20,
                            policy='focus_aware', prediction=prediction(), latency_s=1)
                (data if key in data else data['prediction'])[key] = value
                return data
            with self.subTest(key=key, value=value), patch('proactive.client.request', side_effect=response):
                with self.assertRaises(ValueError):
                    await VLMClient('https://example.test').infer(frames)


class AutomaticSceneTests(unittest.IsolatedAsyncioTestCase):
    """Shared camera fixture; every analysis now requires an explicit test."""
    def make_desk(self, runner=None):
        self.now = 100.0
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        desk = Desk(session_runner=runner)
        desk.analysis.recorder = TestRecorder(directory=Path(directory.name))
        self.addAsyncCleanup(desk.close)
        desk.diagnostic = desk.config_ready = True
        desk.viewers = 1
        desk.camera_source = 'real'
        desk.gesture = DeskCamera()
        desk._config = SimpleNamespace(memory_server_url='https://example.test', memory_user_id='test', memory_api_key='private')
        desk.analysis.clock = lambda: self.now

        def preview():
            f = desk.gesture.latest_frame() if desk.camera_source == 'real' else None
            return f if f and not desk.gesture.error and 0 <= self.now-f['captured_at'] <= 2 else None
        desk.preview_frame = preview
        self.capture(desk, self.now, tick=False)
        return desk

    def capture(self, desk, at, *, tick=True):
        self.now = at
        desk.gesture.frames.append(dict(timestamp=1700000000+at, captured_at=at, jpeg='unused', signature=[0]*64))
        if tick:
            desk.analysis.tick()

    async def collect(self, desk, scenario='휴대폰 보기'):
        await desk.command(dict(type='analyze', scenario=scenario))
        await self.fill_round(desk)

    async def fill_round(self, desk):
        base = self.now+.1
        for offset in ((0,) if desk.analysis.variant == 'v1' else (0, 5, 10)):
            self.capture(desk, base+offset)
            await asyncio.sleep(0)

    def records(self, desk):
        path = desk.snapshot()['analysis_recording']['path']
        return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines()] if path else []

    async def test_idle_camera_pir_and_mode_selection_never_start_test(self):
        desk = self.make_desk()
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', new=AsyncMock()) as call:
            for variant in ('v1', 'v2', 'j'):
                await desk.command(dict(type='analysis_variant', variant=variant))
                await desk.command(dict(type='pir', present=True))
                for delta in (.1, 5, 10, 60):
                    self.capture(desk, self.now+delta)
            call.assert_not_awaited()
            self.assertFalse(desk.analysis.enabled)
            self.assertIsNone(desk.analysis.photo_round)
            self.assertIsNone(desk.snapshot()['analysis_test'])
            self.assertEqual(desk.snapshot()['analysis_recording']['count'], 0)
            self.assertEqual(self.records(desk), [])
            with self.assertRaises(ValueError):
                await desk.command(dict(type='auto_analysis', enabled=True))

    async def test_two_manual_rounds_are_fresh_and_do_not_repeat(self):
        desk = self.make_desk()
        sent = []
        async def infer(frames, variant):
            sent.append(frames)
            return dict(benchmark_prediction(), allowed=True)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
            for cycle in range(2):
                start = self.now
                await self.collect(desk)
                await desk.analysis.work
                self.assertEqual(len(sent), cycle+1)
                self.assertGreater(sent[-1][0]['captured_at'], start)
                self.assertEqual([round(f['captured_at']-sent[-1][0]['captured_at'], 3) for f in sent[-1]], [0, 5, 10])
                state = desk.snapshot()
                self.assertEqual(state['analysis_schema'], 5)
                self.assertEqual(state['analysis_phase'], 'paused')
                self.assertFalse(state['analysis_auto'])
                self.assertEqual(state['analysis_test']['status'], 'completed')
                self.assertEqual(state['analysis_test']['number'], cycle+1)
                self.assertTrue(state['analysis_test']['saved'])
                for delta in (.2, 10, 60):
                    self.capture(desk, self.now+delta)
                self.assertEqual(len(sent), cycle+1)
            self.assertFalse(desk.active)
            self.assertFalse(desk.save_raw)
            self.assertIsNone(desk.reminders)

    async def test_total_includes_collection_but_roundtrip_does_not(self):
        desk = self.make_desk()
        release = asyncio.Event()
        async def infer(frames, variant):
            await release.wait()
            return dict(benchmark_prediction(), allowed=True)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
            await self.collect(desk)
            submit = self.now
            self.assertAlmostEqual(submit, 110.1)
            self.capture(desk, submit+12.345)
            self.assertAlmostEqual(desk.snapshot()['analysis_total_elapsed_s'], 22.445, places=3)
            self.capture(desk, submit+28.845)
            with patch('pc_test_app.scene_analysis.time.time', return_value=1):
                release.set()
                await desk.analysis.work
            trial = desk.snapshot()['analysis_test']
            self.assertAlmostEqual(trial['collection_s'], 10.1, places=3)
            self.assertAlmostEqual(trial['roundtrip_s'], 28.845, places=3)
            self.assertAlmostEqual(trial['total_s'], 38.945, places=3)
            self.assertEqual(trial['frame_count'], 3)
            self.assertIsNone(desk.snapshot()['analysis_elapsed_s'])
            self.assertTrue(desk.snapshot()['analysis_stale'])

    async def test_unknown_request_start_does_not_report_zero_elapsed(self):
        desk = self.make_desk()
        release = asyncio.Event()
        async def infer(frames, variant):
            await release.wait()
            return dict(benchmark_prediction(), allowed=True)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
            await self.collect(desk)
            desk.analysis.request_started_at = None
            self.assertIsNone(desk.snapshot()['analysis_elapsed_s'])
            await desk.command(dict(type='cancel_analysis'))
            release.set()
            await desk.analysis.work

    async def test_invalid_scenario_and_duplicate_click_rejected(self):
        desk = self.make_desk()
        for scenario in (None, '', '   ', 5, 'x'*201):
            with self.assertRaises((ValueError, TypeError)):
                await desk.command(dict(type='analyze', scenario=scenario))
        self.assertEqual(self.records(desk), [])
        await desk.command(dict(type='analyze', scenario='독서'))
        run_id = desk.snapshot()['analysis_test']['run_id']
        with self.assertRaises(ValueError):
            await desk.command(dict(type='analyze', scenario='필기'))
        with self.assertRaises(ValueError):
            desk.analysis.set_variant('v1')
        self.assertEqual(desk.snapshot()['analysis_test']['run_id'], run_id)
        await desk.command(dict(type='cancel_analysis'))
        self.assertEqual(desk.snapshot()['analysis_test']['status'], 'cancelled')

    async def test_missed_photo_slot_fails_once_without_invented_frames(self):
        desk = self.make_desk()
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', new=AsyncMock()) as call:
            await desk.command(dict(type='analyze', scenario='필기'))
            self.capture(desk, 100.1)
            self.capture(desk, 100.2)
            self.assertEqual(desk.snapshot()['analysis_collection']['count'], 1)
            self.capture(desk, 106.1)
            self.assertEqual(desk.snapshot()['analysis_test']['status'], 'error')
            for delta in (5, 10, 60):
                self.capture(desk, self.now+delta)
            call.assert_not_awaited()
            self.assertIsNone(desk.analysis.photo_round)
            self.assertEqual(desk.snapshot()['analysis_test']['number'], 1)

    async def test_no_new_frames_finishes_without_network_request(self):
        desk = self.make_desk()
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', new=AsyncMock()) as call:
            await desk.command(dict(type='analyze', scenario='독서'))
            self.now += 21
            desk.analysis.tick()
            self.assertIn(desk.snapshot()['analysis_test']['status'], ('error', 'cancelled'))
            call.assert_not_awaited()
            self.assertIsNone(desk.analysis.photo_round)

    async def test_cancel_drains_http_without_overlap_or_late_success(self):
        desk = self.make_desk()
        release = asyncio.Event()
        async def infer(frames, variant):
            await release.wait()
            return dict(benchmark_prediction(), allowed=True)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer) as call:
            await self.collect(desk)
            work = desk.analysis.work
            await desk.command(dict(type='cancel_analysis'))
            self.assertEqual(desk.snapshot()['analysis_phase'], 'draining')
            self.assertEqual(desk.snapshot()['analysis_test']['status'], 'cancelled')
            self.capture(desk, self.now+.2)
            self.assertIs(desk.analysis.work, work)
            self.assertFalse(work.cancelled())
            with self.assertRaises(ValueError):
                await desk.command(dict(type='analyze', scenario='휴식'))
            release.set()
            await work
            self.assertIsNone(desk.analysis.result)
            self.assertEqual(call.await_count, 1)
            self.assertEqual(desk.snapshot()['analysis_test']['status'], 'cancelled')
            self.assertEqual(desk.snapshot()['analysis_phase'], 'paused')

    async def test_transport_error_records_failure_and_never_auto_retries(self):
        desk = self.make_desk()
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', new=AsyncMock(side_effect=TimeoutError)) as call:
            await self.collect(desk)
            await desk.analysis.work
            self.assertEqual(desk.snapshot()['analysis_test']['status'], 'error')
            self.assertEqual(desk.snapshot()['analysis_error'], 'transport_error')
            self.assertIsNone(desk.analysis.result)
            for delta in (20, 40, 80, 120):
                self.capture(desk, self.now+delta)
            self.assertEqual(call.await_count, 1)
            self.assertIsNone(desk.analysis.photo_round)

    async def test_camera_replacement_discards_late_success_and_error(self):
        for failure in (False, True):
            desk = self.make_desk()
            release = asyncio.Event()
            async def infer(frames, variant):
                await release.wait()
                if failure:
                    raise TimeoutError()
                return dict(benchmark_prediction(), allowed=True)
            with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
                await self.collect(desk)
                work = desk.analysis.work
                await desk.stop_camera()
                self.assertTrue(desk.analysis.busy)
                desk.gesture, desk.camera_source = DeskCamera(), 'real'
                self.capture(desk, self.now+.1)
                self.assertIs(desk.analysis.work, work)
                release.set()
                await work
                self.assertIsNone(desk.analysis.result)
                self.assertEqual(desk.snapshot()['analysis_test']['status'], 'cancelled')
                self.assertFalse(desk.analysis.manual_pending)

    async def test_conversation_keeps_camera_stop_and_returns_to_manual_wait(self):
        end_voice, release = asyncio.Event(), asyncio.Event()
        async def runner(desk):
            desk.ui.update(mode='speaking')
            await end_voice.wait()
        async def infer(frames, variant):
            await release.wait()
            return dict(benchmark_prediction(), allowed=True)
        desk = self.make_desk(runner)
        camera = desk.gesture
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
            await self.collect(desk)
            await desk.command(dict(type='start'))
            await asyncio.sleep(0)
            self.assertIs(desk.gesture, camera)
            self.assertTrue(camera.hand_enabled)
            self.assertEqual(desk.snapshot()['analysis_phase'], 'conversation')
            camera.press()
            self.assertTrue(camera.take_stop())
            release.set()
            await desk.analysis.work
            self.assertIsNone(desk.analysis.result)
            self.assertEqual(desk.snapshot()['analysis_test']['status'], 'cancelled')
            end_voice.set()
            await desk.session_task
            await asyncio.sleep(0)
            self.assertFalse(camera.hand_enabled)
            self.assertIsNone(camera.latest_frame())
            self.capture(desk, self.now+.1)
            self.assertEqual(desk.snapshot()['analysis_phase'], 'paused')
            self.assertFalse(desk.analysis.manual_pending)

    async def test_cancelled_camera_close_cannot_overlap_replacement_owner(self):
        desk = self.make_desk()
        started, release = threading.Event(), threading.Event()
        def close():
            started.set()
            release.wait(5)
        old = desk.gesture
        old.close = close
        replacement = DeskCamera()
        replacement.start = Mock()
        with patch('pc_test_app.camera.DeskCamera', return_value=replacement):
            closing = asyncio.create_task(desk.command(dict(type='camera', source='simulated')))
            while not started.is_set():
                await asyncio.sleep(.005)
            closing.cancel()
            opening = asyncio.create_task(desk.command(dict(type='camera', source='real')))
            await asyncio.sleep(.02)
            replacement.start.assert_not_called()
            release.set()
            await asyncio.gather(closing, return_exceptions=True)
            await opening
            replacement.start.assert_called_once()
            self.assertIs(desk.gesture, replacement)
            self.assertFalse(desk.analysis.enabled)
            self.assertIsNone(desk.analysis.photo_round)

    async def test_cancelled_before_session_runs_returns_to_scene(self):
        desk = self.make_desk(lambda d: asyncio.Event().wait())
        desk.start_session()
        desk.session_task.cancel()
        await asyncio.gather(desk.session_task, return_exceptions=True)
        self.assertFalse(desk.gesture.hand_enabled)
        self.assertFalse(desk.active)

    async def test_no_viewer_or_camera_error_prevents_start(self):
        desk = self.make_desk()
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', new=AsyncMock()) as call:
            desk.viewers = 0
            with self.assertRaises(ValueError):
                await desk.command(dict(type='analyze', scenario='휴식'))
            desk.viewers = 1
            desk.gesture.error = 'failure'
            with self.assertRaises(ValueError):
                await desk.command(dict(type='analyze', scenario='휴식'))
            self.assertIsNone(desk.analysis.photo_round)
            call.assert_not_awaited()

    async def test_result_freshness_still_uses_capture_not_response(self):
        desk = self.make_desk()
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', new=AsyncMock(return_value=dict(benchmark_prediction(), allowed=True))):
            await self.collect(desk)
            await desk.analysis.work
        self.assertFalse(desk.snapshot()['analysis_stale'])
        self.capture(desk, self.now+21, tick=False)
        self.assertTrue(desk.snapshot()['analysis_stale'])
        self.assertTrue(desk.analysis.result['allowed'])
        desk.analysis.invalidate()
        self.assertTrue(desk.snapshot()['analysis_stale'])


class SceneTransportTests(unittest.TestCase):
    def test_last_viewer_invalidates_inflight_result_and_releases_camera(self):
        with tempfile.TemporaryDirectory() as directory:
            desk = Desk()
            desk.analysis.recorder = TestRecorder(directory=Path(directory))
            desk.diagnostic = True
            camera = DeskCamera()
            camera.frames.append(dict(timestamp=time.time(), captured_at=time.monotonic(), jpeg='unused', signature=[0]*64))
            desk.gesture, desk.camera_source = camera, 'real'
            desk._config = SimpleNamespace(memory_server_url='https://example.test', memory_user_id='test', memory_api_key='test')
            release, started = threading.Event(), threading.Event()
            async def infer(frames, variant):
                started.set()
                await asyncio.to_thread(release.wait, 8)
                return dict(benchmark_prediction(), variant=variant, allowed=True)
            async def start_fresh_test():
                desk.analysis.set_variant('v1')
                desk.analysis.request_now('휴식')
                await asyncio.sleep(.02)  # Advance the Windows monotonic clock past the click.
                camera.frames.append(dict(timestamp=time.time(), captured_at=time.monotonic(), jpeg='unused', signature=[0]*64))
                desk.analysis.tick()
            with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
                with TestClient(create_app(desk, configure=False), base_url='http://127.0.0.1:18768') as client:
                    try:
                        with client.websocket_connect('/ws', headers={'origin':'http://127.0.0.1:18768','host':'127.0.0.1:18768'}) as ws:
                            ws.receive_json()
                            client.portal.call(start_fresh_test)
                            self.assertTrue(started.wait(2))
                            # Let the real disconnect finish before TestClient cancels its scope.
                            ws.close()
                            deadline = time.monotonic()+5
                            while time.monotonic()<deadline and desk.camera_source != 'simulated':
                                time.sleep(.05)
                            self.assertEqual(desk.camera_source, 'simulated')
                            self.assertTrue(camera._closing)
                            self.assertTrue(desk.analysis.busy)
                            self.assertNotEqual(desk.analysis.work_generation, desk.analysis.generation)
                            self.assertEqual(desk.snapshot()['analysis_test']['status'], 'cancelled')
                    finally:
                        release.set()
            self.assertIsNone(desk.analysis.result)
            self.assertFalse(desk.active)


if __name__ == '__main__':
    unittest.main()
