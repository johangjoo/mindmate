import asyncio
import unittest
from unittest.mock import patch

from test_scene_analysis import AutomaticSceneTests, benchmark_prediction


class BenchmarkSceneTests(AutomaticSceneTests):
    # The inherited lifecycle cases run once, in test_scene_analysis.py.
    async def test_v1_requires_click_and_one_fresh_frame_per_test(self):
        desk = self.make_desk()
        sent = []
        async def infer(frames, variant):
            sent.append((frames, variant))
            return dict(benchmark_prediction(), variant=variant, allowed=True)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
            await desk.command(dict(type='analysis_variant', variant='v1'))
            self.capture(desk, 100.1)
            self.assertEqual(sent, [])
            self.assertEqual(desk.snapshot()['analysis_frame_count'], 1)
            for number in (1, 2):
                start = self.now
                await self.collect(desk)
                await desk.analysis.work
                self.assertEqual(len(sent), number)
                self.assertEqual(len(sent[-1][0]), 1)
                self.assertGreater(sent[-1][0][0]['captured_at'], start)
                self.assertEqual(sent[-1][1], 'v1')
                self.assertAlmostEqual(desk.snapshot()['analysis_test']['total_s'], .1)
                self.capture(desk, self.now+30)
                self.assertEqual(len(sent), number)
            summary = desk.snapshot()['analysis_measurements']['v1']
            self.assertNotIn('now', summary)
            self.assertNotIn('jpeg', summary)

    async def test_three_image_modes_use_actual_triplet_and_explicit_new_round(self):
        for variant in ('v2', 'v2_legacy', 'j'):
            desk = self.make_desk()
            sent = []
            async def infer(frames, mode):
                sent.append((frames, mode))
                return dict(benchmark_prediction(), variant=mode, allowed=False)
            with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
                desk.analysis.set_variant(variant)
                self.capture(desk, self.now+10)
                self.assertEqual(sent, [])
                for _ in range(2):
                    await self.collect(desk, '독서')
                    await desk.analysis.work
                    self.assertFalse(desk.analysis.manual_pending)
                    self.assertEqual(desk.snapshot()['analysis_phase'], 'paused')
                self.assertEqual(len(sent), 2)
                for frames, mode in sent:
                    self.assertEqual(mode, variant)
                    self.assertEqual([round(f['captured_at']-frames[0]['captured_at'], 3) for f in frames], [0, 5, 10])
                self.assertGreater(sent[1][0][0]['captured_at'], sent[0][0][-1]['captured_at'])

    async def test_switch_requires_cancel_and_drain_and_never_starts_next_mode(self):
        for failure in (False, True):
            desk = self.make_desk()
            release = asyncio.Event()
            calls = []
            async def infer(frames, variant):
                calls.append(variant)
                if len(calls) == 1:
                    await release.wait()
                    if failure:
                        raise TimeoutError()
                return dict(benchmark_prediction(), variant=variant, allowed=True)
            with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
                await self.collect(desk)
                previous = desk.analysis.work
                with self.assertRaises(ValueError):
                    desk.analysis.set_variant('v1')
                await desk.command(dict(type='cancel_analysis'))
                with self.assertRaises(ValueError):
                    desk.analysis.set_variant('v1')
                self.assertEqual(desk.snapshot()['analysis_phase'], 'draining')
                release.set()
                await previous
                desk.analysis.set_variant('v1')
                self.capture(desk, self.now+.1)
                self.assertEqual(calls, ['j'])
                self.assertIsNone(desk.analysis.result)
                self.assertEqual(desk.analysis.measurements, {})
                self.assertFalse(desk.analysis.manual_pending)
                await self.collect(desk)
                await desk.analysis.work
                self.assertEqual(calls, ['j', 'v1'])
                self.assertEqual(desk.analysis.result['variant'], 'v1')

    async def test_mode_selection_with_camera_off_has_no_side_effects(self):
        desk = self.make_desk()
        await desk.stop_camera()
        for variant in ('v1', 'v2', 'v2_legacy', 'j'):
            await desk.command(dict(type='analysis_variant', variant=variant))
            self.assertFalse(desk.analysis.manual_pending)
            self.assertIsNone(desk.analysis.photo_round)
            self.assertEqual(desk.snapshot()['analysis_phase'], 'off')
            self.assertIsNone(desk.snapshot()['analysis_test'])

    async def test_invalid_model_response_preserves_times_and_is_error_not_impossible(self):
        desk = self.make_desk()
        async def infer(frames, variant):
            self.now += 2.3
            return dict(benchmark_prediction(), variant=variant, allowed=None, valid=False,
                        error='output_limit', generation_s=None, server_s=1.5)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer) as call:
            desk.analysis.set_variant('v1')
            desk.preview_frame = lambda: desk.gesture.latest_frame()
            await self.collect(desk)
            await desk.analysis.work
            state = desk.snapshot()
            self.assertEqual(state['analysis_error'], 'output_limit')
            self.assertIsNone(state['analysis_result']['allowed'])
            self.assertIsNone(state['analysis_result']['generation_s'])
            self.assertEqual(state['analysis_result']['server_s'], 1.5)
            self.assertEqual(state['analysis_test']['status'], 'error')
            self.assertAlmostEqual(state['analysis_test']['roundtrip_s'], 2.3)
            self.assertAlmostEqual(state['analysis_test']['total_s'], 2.4)
            self.capture(desk, self.now+100)
            self.assertEqual(call.await_count, 1)

    async def test_switch_rejects_active_conversation_and_invalid_variant(self):
        finish = asyncio.Event()
        desk = self.make_desk(lambda d: finish.wait())
        with self.assertRaises(ValueError):
            await desk.command(dict(type='analysis_variant', variant='other'))
        desk.start_session()
        await asyncio.sleep(0)
        with self.assertRaises(ValueError):
            await desk.command(dict(type='analysis_variant', variant='v1'))
        self.assertEqual(desk.analysis.variant, 'j')
        self.assertTrue(desk.gesture.hand_enabled)
        finish.set()
        await desk.session_task

    async def test_transport_failure_elapsed_is_not_a_successful_total(self):
        desk = self.make_desk()
        async def infer(frames, variant):
            self.now += 1
            raise TimeoutError()
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer) as call:
            desk.analysis.set_variant('v1')
            await self.collect(desk)
            await desk.analysis.work
            state = desk.snapshot()
            self.assertIsNone(state['analysis_result'])
            trial = state['analysis_test']
            self.assertIsNone(trial['roundtrip_s'])
            self.assertAlmostEqual(trial['request_elapsed_s'], 1)
            self.assertIsNone(trial['total_s'])
            row = state['analysis_measurements']['v1']
            self.assertIsNone(row['generation_s'])
            self.assertIsNone(row['allowed'])
            self.capture(desk, self.now+120)
            self.assertEqual(call.await_count, 1)

    async def test_partial_round_cancel_and_history_keep_original_mode(self):
        desk = self.make_desk()
        async def infer(frames, variant):
            return dict(benchmark_prediction(), variant=variant, allowed=True)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer) as call:
            desk.analysis.set_variant('v2')
            await desk.command(dict(type='analyze', scenario='독서'))
            self.capture(desk, self.now+.1)
            self.capture(desk, self.now+5)
            self.assertEqual(desk.snapshot()['analysis_collection']['count'], 2)
            with self.assertRaises(ValueError):
                desk.analysis.set_variant('v1')
            await desk.command(dict(type='cancel_analysis'))
            desk.analysis.set_variant('v1')
            call.assert_not_awaited()
            await self.collect(desk)
            await desk.analysis.work
            desk.analysis.set_variant('j')
            self.assertIsNone(desk.analysis.result)
            self.assertEqual(set(desk.analysis.measurements), {'v1'})
            results = [r for r in self.records(desk) if r['event'] == 'result']
            self.assertEqual([r['variant'] for r in results], ['v2', 'v1'])
            self.assertEqual([r['status'] for r in results], ['cancelled', 'completed'])

    async def test_legacy_round_preserves_timing_response_and_separate_journal_tag(self):
        desk = self.make_desk()
        observation = '  The user is resting.\nHands are disengaged.  '
        historical_ref = '6ef65674de00b138c2968648a9faf32037b694fa'
        calls = []

        async def infer(frames, variant):
            calls.append((frames, variant))
            self.capture(desk, self.now+2.789, tick=False)
            return dict(benchmark_prediction(), variant=variant, allowed=True,
                        now=observation, generation_s=2.1, server_s=2.4,
                        ysi_ref=historical_ref, prompt_sha256='b'*64,
                        prediction={'past': 'rest', 'now': observation, 'intent': 'RESTING',
                                    'decision': 'ASK_PERMISSION', 'reason': 'supported posture'},
                        config={'prompt_id': 'mock-legacy-strict-rest', 'language': 'en',
                                'max_pixels': 262144, 'max_new_tokens': 160,
                                'verdict_basis': 'strict-rest'})

        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
            await desk.command(dict(type='analysis_variant', variant='v2_legacy'))
            self.capture(desk, self.now+.1)
            self.assertEqual(calls, [])
            await self.collect(desk, '휴식')
            await desk.analysis.work
            state = desk.snapshot()
            trial = state['analysis_test']
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][1], 'v2_legacy')
            self.assertEqual(len(calls[0][0]), 3)
            self.assertEqual(trial['variant'], 'v2_legacy')
            self.assertEqual(trial['status'], 'completed')
            self.assertTrue(trial['saved'])
            self.assertAlmostEqual(trial['collection_s'], 10.1)
            self.assertAlmostEqual(trial['roundtrip_s'], 2.789)
            self.assertAlmostEqual(trial['total_s'], 12.889)
            self.assertEqual(state['analysis_result']['now'], observation)
            self.assertEqual(state['analysis_measurements']['v2_legacy']['roundtrip_s'], 2.789)

            rows = self.records(desk)
            self.assertEqual([r['event'] for r in rows], ['start', 'result'])
            self.assertTrue(all(r['variant'] == 'v2_legacy' for r in rows))
            result = rows[-1]
            self.assertEqual(result['response'], state['analysis_result'])
            self.assertEqual(result['response']['ysi_ref'], historical_ref)
            self.assertEqual([f['offset_s'] for f in result['frames']], [0, 5, 10])
            self.assertTrue(all(set(f) == {'timestamp', 'offset_s'} for f in result['frames']))
            self.assertAlmostEqual(result['roundtrip_s'], 2.789)
            self.assertAlmostEqual(result['total_s'], 12.889)

            await desk.command(dict(type='analysis_variant', variant='v2'))
            self.capture(desk, self.now+30)
            self.assertEqual(len(calls), 1)
            self.assertIsNone(desk.analysis.result)
            self.assertEqual(set(desk.analysis.measurements), {'v2_legacy'})
            self.assertEqual(self.records(desk), rows)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(BenchmarkSceneTests(name) for name in BenchmarkSceneTests.__dict__ if name.startswith('test_'))
