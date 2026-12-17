"""Synthetic capture-to-journal coverage through the real benchmark validator."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from test_scene_analysis import AutomaticSceneTests
from test_benchmark_client import v3_prediction, v3_response


class YSIRoundtripTests(AutomaticSceneTests):
    async def assert_frequency_roundtrip(self, frequency, threshold, expected, variant='v3'):
        desk = self.make_desk()
        await desk.command(dict(type='analysis_judgement', policy='ysi', frequency=frequency))
        self.assertEqual(desk.analysis.variant, 'v3')
        await desk.command(dict(type='analysis_variant', variant=variant))
        scenario = 'synthetic label kept only in the local journal'
        sent, replies, originals = [], [], []
        prediction = v3_prediction(score=.60, decision='WAIT', now='  resting on sofa\n  ')

        def transport(url, headers, method, body, timeout):
            # infer and validate_response remain real; only HTTP is substituted.
            self.assertEqual(url, 'https://example.test/users/test/inference/vlm/v1/benchmark')
            self.assertEqual((method, timeout), ('POST', 90))
            self.assertEqual(set(body), {'request_id', 'variant', 'frames'})
            self.assertEqual(body['variant'], variant)
            self.assertEqual(len(body['frames']), 3)
            self.assertTrue(all(set(frame) == {'timestamp', 'jpeg'} for frame in body['frames']))
            self.assertNotIn(scenario, json.dumps(body))
            self.assertEqual([round(frame['timestamp']-body['frames'][0]['timestamp'], 3)
                              for frame in body['frames']], [0, 5, 10])
            reply = v3_response(body, prediction=deepcopy(prediction))
            reply.update(execution_backend='notebook', relay_s=1.8)
            self.assertTrue(reply['allowed'])  # Candidate eligibility survives raw WAIT.
            sent.append(deepcopy(body))
            replies.append(reply)
            originals.append(deepcopy(reply))
            return reply

        with patch('pc_test_app.benchmark_client.request', side_effect=transport) as request:
            await self.collect(desk, scenario)
            await desk.analysis.work
        request.assert_called_once()
        self.assertEqual(len(sent), 1)
        self.assertEqual(replies[0], originals[0])

        state = desk.snapshot()
        self.assertEqual(state['analysis_schema'], 5)
        self.assertEqual(state['analysis_phase'], 'paused')
        self.assertFalse(state['analysis_auto'])
        self.assertEqual(state['analysis_result'], originals[0])
        self.assertEqual(state['analysis_result']['now'], prediction['now'])
        self.assertEqual(state['analysis_result']['raw_decision'], 'WAIT')
        self.assertIs(state['analysis_result']['allowed'], True)
        self.assertEqual(desk.analysis.action_gate(), None if expected else 'YSI 점수 조건 미충족')

        judgement = state['analysis_judgement']
        self.assertEqual(judgement['schema'], 2)
        self.assertEqual(judgement['policy'], 'ysi')
        self.assertEqual(judgement['frequency'], frequency)
        self.assertEqual(judgement['required'], 1)
        self.assertEqual(judgement['streak'], int(expected))
        self.assertEqual(judgement['policy_round'], 1)
        self.assertIs(judgement['condition_met'], expected)
        self.assertIs(judgement['action_ready'], expected)
        self.assertEqual(len(judgement['recent']), 1)

        trial = state['analysis_test']
        self.assertEqual(trial['status'], 'completed')
        self.assertEqual(trial['frame_count'], 3)
        self.assertEqual(trial['target_frame_count'], 3)
        self.assertEqual(trial['scenario'], scenario)
        self.assertTrue(trial['saved'])
        self.assertEqual(trial['collection_s'], 10.1)
        self.assertEqual(trial['roundtrip_s'], 0)
        self.assertEqual(trial['total_s'], 10.1)
        measurement = state['analysis_measurements'][variant]
        self.assertIs(measurement['allowed'], True)
        self.assertEqual(measurement['server_target'], 'pc')
        self.assertEqual(measurement['execution_backend'], 'notebook')
        self.assertEqual(measurement['relay_s'], 1.8)
        self.assertEqual(measurement['generation_s'], originals[0]['generation_s'])

        records = self.records(desk)
        self.assertEqual([row['event'] for row in records], ['start', 'result'])
        start, result = records
        for value in (trial, measurement, start, result, result['response']):
            self.assertEqual(value['variant'], variant)
        self.assertEqual(start['run_id'], trial['run_id'])
        self.assertEqual(result['run_id'], trial['run_id'])
        self.assertEqual(start['frequency'], frequency)
        self.assertIsNone(start['score'])
        self.assertIsNone(start['effective_allowed'])
        self.assertEqual(result['response'], originals[0])
        self.assertEqual(result['response']['raw'], originals[0]['raw'])
        self.assertEqual(result['scenario'], scenario)
        self.assertEqual([frame['offset_s'] for frame in result['frames']], [0, 5, 10])
        self.assertTrue(all(set(frame) == {'timestamp', 'offset_s'} for frame in result['frames']))
        self.assertEqual(result['timing_end'], 'response')
        self.assertEqual(state['analysis_recording']['count'], 1)
        self.assertEqual(state['analysis_recording']['pending_count'], 0)
        for value in (judgement, judgement['recent'][0], trial, measurement, result):
            self.assertEqual(value['judgement_schema'], 2)
            self.assertEqual(value['policy'], 'ysi')
            self.assertEqual(value['frequency'], frequency)
            self.assertEqual(value['threshold'], threshold)
            self.assertEqual(value['score'], .60)
            self.assertIs(value['effective_allowed'], expected)
        self.assertFalse(state['reminder_enabled'])
        self.assertFalse(desk.active)
        self.assertFalse(desk.save_raw)
        self.assertIsNone(desk.reminders)

    async def test_frequent_allows_wait_candidate_at_score_point_six(self):
        await self.assert_frequency_roundtrip('frequent', .55, True)

    async def test_occasional_blocks_same_wait_candidate_at_score_point_six(self):
        await self.assert_frequency_roundtrip('occasional', .70, False)

    async def test_when_needed_blocks_same_wait_candidate_at_score_point_six(self):
        await self.assert_frequency_roundtrip('when_needed', .85, False)

    async def test_v3_5_uses_the_same_frequency_gate_and_preserves_its_own_record(self):
        for frequency, threshold, expected in [('frequent', .55, True), ('occasional', .70, False),
                                               ('when_needed', .85, False)]:
            with self.subTest(frequency=frequency):
                await self.assert_frequency_roundtrip(frequency, threshold, expected, 'v3_5')


def load_tests(loader, tests, pattern):
    # Reuse the camera helpers without rerunning the inherited base test suite.
    return unittest.TestSuite(YSIRoundtripTests(name) for name in YSIRoundtripTests.__dict__
                              if name.startswith('test_'))


if __name__ == '__main__':
    unittest.main()
