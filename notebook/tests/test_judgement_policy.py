import asyncio
import math
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_scene_analysis import AutomaticSceneTests, benchmark_prediction
from pc_test_app.judgement_policy import JudgementPolicy
from pc_test_app.reminders import DeskReminders


def score_response(score=.72, *, attention='CASUAL', decision='WAIT', candidate=True, issues=None):
    prediction = dict(past='browsing phone', now='resting on sofa', intent='RESTING',
                      attention=attention, decision=decision, reason='hands away from tools', score=score)
    return dict(benchmark_prediction(), variant='v3', now=prediction['now'], allowed=candidate,
                prediction=prediction, score=score, raw_decision=decision,
                issues=list(issues or []), raw='unchanged synthetic model output')


class PolicyTests(unittest.TestCase):
    def test_ysi_inclusive_boundaries_and_wait_are_one_completed_observation(self):
        for frequency, threshold in [('frequent', .55), ('occasional', .70), ('when_needed', .85)]:
            policy = JudgementPolicy()
            policy.policy, policy.frequency = 'ysi', frequency
            for n, value in enumerate([math.nextafter(threshold, 0), threshold,
                                       math.nextafter(threshold, 1)], 1):
                response = score_response(value)
                original = deepcopy(response)
                result = policy.record(dict(number=n, run_id=str(n), status='completed',
                    ended_at='2026-12-01T01:00:00Z', error=None), response)
                self.assertEqual(result['threshold'], threshold)
                self.assertEqual(result['effective_allowed'], value >= threshold)
                self.assertEqual(result['condition_met'], value >= threshold)
                self.assertEqual(result['required'], 1)
                self.assertEqual(result['streak'], int(value >= threshold))
                self.assertEqual(response, original)
            self.assertEqual(policy.snapshot()['schema'], 2)

    def test_ysi_rejects_invalid_scores_attention_and_length_without_clamping(self):
        for score in [None, True, '0.85', float('nan'), float('inf'), -1, 2, 10**400]:
            policy = JudgementPolicy()
            policy.policy = 'ysi'
            row = policy.record(dict(number=1, run_id='one', status='completed',
                ended_at='2026-12-01T01:00:00Z', error=None), score_response(score))
            self.assertIsNone(row['score'])
            self.assertIsNone(row['effective_allowed'])
            self.assertFalse(row['condition_met'])
        for changes in [dict(attention='FOCUSED'), dict(attention='UNKNOWN'),
                        dict(issues=['length_contract']), dict(candidate=False)]:
            policy = JudgementPolicy()
            policy.policy = 'ysi'
            row = policy.record(dict(number=1, run_id='one', status='completed',
                ended_at='2026-12-01T01:00:00Z', error=None), score_response(1, **changes))
            self.assertEqual(row['score'], 1)
            self.assertIs(row['effective_allowed'], False)
            self.assertFalse(row['condition_met'])

    def test_unknown_error_disallowed_break_and_uuid_is_counted_once(self):
        policy = JudgementPolicy()
        policy.frequency = 'when_needed'
        for n, raw in enumerate([True, True, None, True, False, True, 'error', True, True, True], 1):
            trial = dict(number=n, run_id=str(n), status='error' if raw == 'error' else 'completed',
                         ended_at='2026-11-29T01:00:00+00:00', error=None)
            policy.record(trial, dict(valid=raw != 'error', allowed=raw))
            before = deepcopy(policy.snapshot())
            policy.record(trial, dict(valid=True, allowed=True))
            policy.record(dict(trial, number=99), dict(valid=True, allowed=True))
            self.assertEqual(before, policy.snapshot())
            if n in (3, 5, 7):
                self.assertEqual(policy.streak, 0)
        self.assertEqual(policy.streak, 3)
        self.assertTrue(policy.snapshot()['condition_met'])
        self.assertEqual([r['number'] for r in policy.recent], [8, 9, 10])
        policy.reset('context')
        policy.record(trial, dict(valid=True, allowed=True))
        self.assertEqual(policy.streak, 0)


class JHJSceneTests(AutomaticSceneTests):
    async def result(self, desk, *, allowed=True, valid=True, error=None):
        response = dict(benchmark_prediction(), variant=desk.analysis.variant,
                        allowed=allowed, valid=valid, error=error,
                        prediction={'now': ' synthetic observation\nunchanged '})
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', return_value=response):
            await self.collect(desk, 'synthetic action')
            await desk.analysis.work
        return response

    async def test_default_and_each_threshold_count_analyses_not_photos(self):
        for frequency, required in [('frequent', 1), ('occasional', 2), ('when_needed', 3)]:
            desk = self.make_desk()
            await desk.command(dict(type='analysis_judgement', policy='jhj', frequency=frequency))
            for n in range(1, required+1):
                await desk.command(dict(type='analyze', scenario='synthetic action'))
                self.capture(desk, self.now+.1)
                self.capture(desk, self.now+5)
                self.assertEqual(desk.analysis.judgement.streak, n-1)
                response = dict(benchmark_prediction(), allowed=True)
                with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', return_value=response):
                    self.capture(desk, self.now+5)
                    await desk.analysis.work
                p = desk.snapshot()['analysis_judgement']
                self.assertEqual(p['streak'], n)
                self.assertEqual(p['condition_met'], n >= required)
                self.assertEqual(p['action_ready'], n >= required)
                self.assertFalse(desk.snapshot()['reminder_enabled'])
            self.assertEqual(len(desk.analysis.judgement.recent), required)

    async def test_manual_gap_and_stale_observation_do_not_expire_history(self):
        desk = self.make_desk()
        desk.analysis.set_judgement('jhj', 'when_needed')
        for n in range(1, 5):
            await self.result(desk)
            self.assertEqual(desk.analysis.judgement.streak, min(3, n))
            self.capture(desk, self.now+300)
            state = desk.snapshot()
            self.assertEqual(state['analysis_judgement']['streak'], min(3, n))
            self.assertTrue(state['analysis_stale'])
            self.assertFalse(state['analysis_judgement']['action_ready'])
        self.assertEqual([r['number'] for r in state['analysis_judgement']['recent']], [2, 3, 4])
        await desk.command(dict(type='analyze', scenario='synthetic action'))
        original_epoch = desk.analysis.test['policy_epoch']
        self.assertTrue(desk.snapshot()['analysis_judgement']['condition_met'])
        self.assertFalse(desk.snapshot()['analysis_judgement']['action_ready'])
        await desk.command(dict(type='cancel_analysis'))
        self.assertEqual(desk.snapshot()['analysis_judgement']['recent'], [])
        cancelled = self.records(desk)[-1]
        self.assertEqual(cancelled['policy_epoch'], original_epoch)
        self.assertEqual(cancelled['streak'], 3)
        self.assertEqual(cancelled['policy_reset']['streak'], 0)
        self.assertGreater(cancelled['policy_reset']['policy_epoch'], original_epoch)

    async def test_errors_break_streak_preserve_original_response_and_known_times(self):
        desk = self.make_desk()
        desk.analysis.set_judgement('jhj', 'occasional')
        for error in ('invalid_model_output', 'output_limit', 'inference_error'):
            await self.result(desk)
            original = await self.result(desk, allowed=None, valid=False, error=error)
            self.assertEqual(desk.analysis.judgement.streak, 0)
            row = self.records(desk)[-1]
            self.assertEqual(row['response'], original)
            self.assertEqual(row['response']['generation_s'], 1)
            self.assertEqual(row['raw_verdict'], 'error')
            self.assertEqual(row['frequency'], 'occasional')
        await self.result(desk)
        await self.result(desk, allowed=False)
        self.assertEqual(desk.analysis.judgement.streak, 0)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=TimeoutError):
            await self.collect(desk)
            await desk.analysis.work
        self.assertEqual(desk.analysis.judgement.recent[-1]['raw_verdict'], 'error')

    async def test_poll_review_retry_and_duplicate_finish_do_not_count(self):
        desk = self.make_desk()
        original = await self.result(desk)
        before = deepcopy(desk.analysis.judgement.snapshot())
        for _ in range(5):
            desk.snapshot()
            desk.analysis._finish('completed', response=original)
            desk.analysis.retry_recording()
        trial = desk.analysis.test
        desk.analysis.review(trial['run_id'], 'correct', 'correct', 'synthetic note')
        self.assertEqual(before, desk.analysis.judgement.snapshot())
        rows = self.records(desk)
        self.assertEqual([r['event'] for r in rows], ['start', 'result', 'review'])
        self.assertEqual(rows[-1]['streak'], 1)
        self.assertEqual(rows[0]['streak'], 0)

    async def test_context_commands_reset_but_reselect_same_setting_does_not(self):
        for command in [dict(type='analysis_variant', variant='v1'),
                        dict(type='analysis_server_target', target='notebook'),
                        dict(type='analysis_judgement', policy='jhj', frequency='occasional'),
                        dict(type='camera_test_mode', mode='hand'),
                        dict(type='cancel_analysis'), dict(type='camera', source='simulated'),
                        dict(type='scene', scene='study'), dict(type='pir', present=True),
                        dict(type='options', save_raw=True)]:
            desk = self.make_desk()
            desk._local_benchmark_token = 'synthetic-only'
            await self.result(desk)
            await desk.command(dict(type='analysis_judgement', policy='jhj', frequency='frequent'))
            self.assertEqual(desk.analysis.judgement.streak, 1)
            await desk.command(command)
            self.assertEqual(desk.analysis.judgement.streak, 0, command)
            self.assertEqual(list(desk.analysis.judgement.recent), [], command)

    async def test_failed_result_write_retry_does_not_duplicate_policy_or_result(self):
        desk = self.make_desk()
        release = asyncio.Event()
        async def infer(*args):
            await release.wait()
            return dict(benchmark_prediction(), allowed=True)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
            await self.collect(desk)
            with patch.object(desk.analysis.recorder, 'flush', return_value=False):
                release.set()
                await desk.analysis.work
            self.assertEqual(len(desk.analysis.recorder.pending), 1)
            self.assertFalse(desk.analysis.test['saved'])
            before = deepcopy(desk.analysis.judgement.snapshot())
            with self.assertRaises(ValueError):
                desk.analysis.request_now('synthetic action')
            desk.analysis.retry_recording()
            desk.analysis.retry_recording()
        self.assertEqual(before, desk.analysis.judgement.snapshot())
        self.assertEqual([r['event'] for r in self.records(desk)], ['start', 'result'])
        self.assertTrue(desk.analysis.test['saved'])

    async def test_policy_change_locked_and_late_old_response_discarded(self):
        desk = self.make_desk()
        await self.result(desk)
        release = asyncio.Event()
        async def infer(*args):
            await release.wait()
            return dict(benchmark_prediction(), allowed=True)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
            await desk.command(dict(type='analyze', scenario='synthetic action'))
            with self.assertRaises(ValueError):
                desk.analysis.set_judgement('jhj', 'occasional')
            await self.fill_round(desk)
            await desk.command(dict(type='cancel_analysis'))
            with self.assertRaises(ValueError):
                desk.analysis.set_judgement('jhj', 'occasional')
            release.set()
            await desk.analysis.work
        self.assertEqual(desk.analysis.judgement.streak, 0)
        self.assertEqual(list(desk.analysis.judgement.recent), [])
        self.assertFalse(desk.analysis.result_valid)
        desk.analysis.set_judgement('jhj', 'occasional')
        self.assertFalse(desk.analysis.manual_pending)

    async def test_conversation_camera_failure_and_invalid_policy(self):
        finish = asyncio.Event()
        desk = self.make_desk(lambda d: finish.wait())
        await self.result(desk)
        for policy, frequency in [('other', 'frequent'), ('jhj', 'other'), ('jhj', {})]:
            with self.assertRaises(ValueError):
                desk.analysis.set_judgement(policy, frequency)
        self.assertEqual(desk.analysis.judgement.streak, 1)
        desk.start_session()
        with self.assertRaises(ValueError):
            desk.analysis.set_judgement('jhj', 'occasional')
        self.assertEqual(desk.analysis.judgement.streak, 0)
        finish.set()
        await desk.session_task
        await asyncio.sleep(0)
        self.capture(desk, self.now+.1)
        await self.result(desk)
        desk.gesture.error = 'synthetic camera failure'
        desk.analysis.tick()
        self.assertEqual(desk.analysis.judgement.streak, 0)

    async def test_actual_reminder_gate_cannot_bypass_final_scene_or_safety_checks(self):
        desk = self.make_desk()
        desk.present = True
        desk.analysis.set_judgement('jhj', 'occasional')
        reminders = DeskReminders(desk, SimpleNamespace())
        now = datetime.now(timezone.utc)
        reminders.clock = lambda: self.now
        reminders.now = lambda: now
        reminders.fetched = self.now
        reminders.snapshot = dict(settings={'settings_version': 1},
                                  candidates=[{'task_id': 1, 'version': 'synthetic-version'}])
        await self.result(desk)
        with patch('pc_test_app.reminders.allowed', return_value=True):
            self.assertIn('자동 알림 꺼짐', reminders.gate())
            desk.diagnostic = False  # Gate-only mock, never start the reminder runtime.
            self.assertEqual(reminders.gate(), 'JHJ 연속 조건 대기')
            desk.diagnostic = True
            await self.result(desk)
            desk.diagnostic = False
            reminders.fetched = self.now
            self.assertIsNone(reminders.gate())
            offer = SimpleNamespace(character_id=desk.ui.character_id, settings_version=1,
                                    task={'task_id':1, 'version':'synthetic-version',
                                          'expires_at':(now-timedelta(seconds=1)).isoformat()})
            self.assertEqual(reminders.gate(offer), '일정 만료 또는 시작 전')
            desk.present = False
            self.assertIn('PIR', reminders.gate())
            desk.present = True
            self.capture(desk, self.now+30)
            reminders.fetched = self.now
            self.assertEqual(reminders.gate(), '최신 관측 필요')
        with patch('pc_test_app.reminders.allowed', return_value=False):
            self.assertIn('허용시간', reminders.gate())


class YSISceneTests(AutomaticSceneTests):
    async def score_result(self, desk, response):
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', return_value=response) as infer:
            await self.collect(desk, 'synthetic action')
            await desk.analysis.work
        self.assertEqual(infer.await_count, 1)
        frames, variant = infer.call_args.args
        self.assertEqual(variant, response['variant'])
        self.assertEqual([round(f['captured_at']-frames[0]['captured_at'], 3) for f in frames], [0, 5, 10])

    async def test_ysi_defaults_to_v3_and_restores_each_previous_jhj_mode_without_request(self):
        for variant in ['j', 'v1', 'v2', 'v2_legacy']:
            desk = self.make_desk()
            desk.analysis.set_variant(variant)
            desk.analysis.set_judgement('ysi', 'frequent')
            self.assertEqual(desk.analysis.variant, 'v3')
            self.assertFalse(desk.analysis.manual_pending)
            for forbidden in ['j', 'v1', 'v2', 'v2_legacy']:
                with self.assertRaises(ValueError):
                    desk.analysis.set_variant(forbidden)
            desk.analysis.set_judgement('jhj', 'occasional')
            self.assertEqual(desk.analysis.variant, variant)
            with self.assertRaises(ValueError):
                desk.analysis.set_variant('v3')
            with self.assertRaises(ValueError):
                desk.analysis.set_variant('v3_5')

    async def test_ysi_version_change_invalidates_the_gate_and_keeps_separate_measurements(self):
        desk = self.make_desk()
        desk.analysis.set_variant('v2_legacy')
        desk.analysis.set_judgement('ysi', 'frequent')
        await self.score_result(desk, score_response(.55))
        first = deepcopy(desk.analysis.measurements['v3'])
        self.assertIsNone(desk.analysis.action_gate())
        await desk.command(dict(type='analysis_variant', variant='v3_5'))
        self.assertIsNone(desk.analysis.result)
        self.assertFalse(desk.snapshot()['analysis_judgement']['action_ready'])
        self.assertEqual(desk.snapshot()['analysis_judgement']['recent'], [])
        desk.analysis.set_judgement('ysi', 'when_needed')
        self.assertEqual(desk.analysis.variant, 'v3_5')
        await self.score_result(desk, dict(score_response(.85), variant='v3_5'))
        self.assertEqual(desk.analysis.measurements['v3'], first)
        self.assertEqual(desk.analysis.measurements['v3_5']['threshold'], .85)
        self.assertIsNone(desk.analysis.action_gate())
        self.capture(desk, self.now+20)
        self.assertIsNone(desk.analysis.action_gate())
        self.capture(desk, self.now+.01)
        self.assertEqual(desk.analysis.action_gate(), '최신 관측 필요')
        desk.analysis.set_judgement('jhj', 'occasional')
        self.assertEqual(desk.analysis.variant, 'v2_legacy')
        desk.analysis.set_judgement('ysi', 'occasional')
        self.assertEqual(desk.analysis.variant, 'v3_5')
        self.assertEqual([r['variant'] for r in self.records(desk) if r['event'] == 'result'],
                         ['v3', 'v3_5'])

    async def test_score_final_gate_journal_and_measurement_preserve_raw_wait(self):
        for frequency, expected in [('frequent', True), ('occasional', False), ('when_needed', False)]:
            desk = self.make_desk()
            desk.analysis.set_judgement('ysi', frequency)
            response = score_response(.60)
            original = deepcopy(response)
            await self.score_result(desk, response)
            state = desk.snapshot()
            self.assertEqual(state['analysis_schema'], 5)
            self.assertEqual(state['analysis_judgement']['schema'], 2)
            self.assertEqual(state['analysis_result'], original)
            self.assertEqual(state['analysis_judgement']['action_ready'], expected)
            self.assertEqual(state['analysis_test']['effective_allowed'], expected)
            measurement = state['analysis_measurements']['v3']
            self.assertIs(measurement['allowed'], True)  # Original server candidate.
            self.assertEqual(measurement['effective_allowed'], expected)
            self.assertEqual(measurement['score'], .60)
            records = self.records(desk)
            self.assertIsNone(records[0]['score'])
            self.assertIsNone(records[0]['effective_allowed'])
            self.assertEqual(records[-1]['response'], original)
            self.assertEqual(records[-1]['effective_allowed'], expected)
            desk.analysis.review(desk.analysis.test['run_id'], 'correct', 'correct', '')
            self.assertEqual(self.records(desk)[-1]['effective_allowed'], expected)

    async def test_frequency_reset_retains_historical_measurement_threshold_and_freshness_gate(self):
        desk = self.make_desk()
        desk.analysis.set_judgement('ysi', 'frequent')
        await self.score_result(desk, score_response(.60))
        before = deepcopy(desk.analysis.measurements['v3'])
        self.capture(desk, self.now+20)
        self.assertIsNone(desk.analysis.action_gate())
        self.capture(desk, self.now+.01)
        self.assertEqual(desk.analysis.action_gate(), '최신 관측 필요')
        self.assertTrue(desk.analysis.judgement.metadata()['condition_met'])
        epoch = desk.analysis.judgement.epoch
        desk.analysis.set_judgement('ysi', 'when_needed')
        self.assertGreater(desk.analysis.judgement.epoch, epoch)
        self.assertEqual(list(desk.analysis.judgement.recent), [])
        self.assertIsNone(desk.analysis.judgement.score)
        self.assertIsNone(desk.analysis.result)
        self.assertEqual(desk.analysis.measurements['v3'], before)
        self.assertEqual(before['threshold'], .55)
        self.assertEqual(desk.analysis.judgement.threshold, .85)

    async def test_ysi_policy_changes_blocked_during_collecting_and_cancel_drain(self):
        desk = self.make_desk()
        desk.analysis.set_judgement('ysi', 'frequent')
        release = asyncio.Event()
        async def infer(*args):
            await release.wait()
            return score_response(.9)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
            desk.analysis.request_now('synthetic action')
            with self.assertRaises(ValueError):
                desk.analysis.set_variant('v3_5')
            with self.assertRaises(ValueError):
                desk.analysis.set_judgement('jhj', 'frequent')
            await self.fill_round(desk)
            with self.assertRaises(ValueError):
                desk.analysis.set_variant('v3_5')
            await desk.command(dict(type='cancel_analysis'))
            with self.assertRaises(ValueError):
                desk.analysis.set_variant('v3_5')
            with self.assertRaises(ValueError):
                desk.analysis.set_judgement('ysi', 'when_needed')
            release.set()
            await desk.analysis.work
        self.assertIsNone(desk.analysis.result)
        self.assertIsNone(desk.analysis.judgement.effective_allowed)
        self.assertEqual(list(desk.analysis.judgement.recent), [])
        desk.analysis.set_judgement('jhj', 'frequent')
        self.assertEqual(desk.analysis.variant, 'j')


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([loader.loadTestsFromTestCase(PolicyTests),
        unittest.TestSuite(JHJSceneTests(name) for name in JHJSceneTests.__dict__ if name.startswith('test_')),
        unittest.TestSuite(YSISceneTests(name) for name in YSISceneTests.__dict__ if name.startswith('test_'))])
