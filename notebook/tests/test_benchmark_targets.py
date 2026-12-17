import asyncio
import json
import unittest
from unittest.mock import patch

import httpx

from pc_test_app.benchmark_client import BenchmarkClient, LocalBenchmarkClient
from test_benchmark_client import response
from test_scene_analysis import AutomaticSceneTests, benchmark_prediction


TOKEN = 'test-local-token-' + 'x' * 32


class LocalTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_loopback_auth_no_proxy_same_request_and_response_contract(self):
        calls = []
        def handler(req):
            body = json.loads(req.content)
            calls.append(body)
            self.assertEqual(str(req.url), 'http://127.0.0.1:18770/v1/benchmark')
            self.assertEqual(req.headers['Authorization'], 'Bearer ' + TOKEN)
            self.assertNotIn('X-API-Key', req.headers)
            self.assertEqual(set(body), {'request_id', 'variant', 'frames'})
            self.assertTrue(all(set(frame) == {'timestamp', 'jpeg'} for frame in body['frames']))
            return httpx.Response(200, json=response(body))
        actual_client = httpx.Client
        def client_factory(**kwargs):
            self.assertIs(kwargs['trust_env'], False)
            self.assertIs(kwargs['follow_redirects'], False)
            self.assertEqual(kwargs['timeout'], 90)
            return actual_client(transport=httpx.MockTransport(handler), **kwargs)
        frames = [dict(timestamp=1000+i*5, jpeg='fake', captured_at=i) for i in range(3)]
        for variant in ('v2_legacy', 'v3', 'v3_5'):
            with patch('pc_test_app.benchmark_client.httpx.Client', side_effect=client_factory):
                result = await LocalBenchmarkClient(TOKEN).infer(frames, variant)
            self.assertEqual(result, response(calls[-1]))
        self.assertEqual(len(calls), 3)

    async def test_v3_loopback_uses_same_strict_score_validation(self):
        calls = []
        def handler(req):
            body = json.loads(req.content)
            calls.append(body)
            data = response(body)
            data['score'] = True
            return httpx.Response(200, json=data)
        actual_client = httpx.Client
        def client_factory(**kwargs):
            return actual_client(transport=httpx.MockTransport(handler), **kwargs)
        frames = [dict(timestamp=1000+i*5, jpeg='fake') for i in range(3)]
        with patch('pc_test_app.benchmark_client.httpx.Client', side_effect=client_factory):
            for variant in ('v3', 'v3_5'):
                with self.subTest(variant=variant), self.assertRaises(ValueError):
                    await LocalBenchmarkClient(TOKEN).infer(frames, variant)
        self.assertEqual([body['variant'] for body in calls], ['v3', 'v3_5'])

    def test_invalid_local_credentials_and_public_http_stay_rejected(self):
        for token in (None, '', 'short', 'x'*513, 'x'*24+'\n', 'x'*24+' ', 'x'*24+'한'):
            with self.subTest(token=token), self.assertRaises(ValueError):
                LocalBenchmarkClient(token)
        with self.assertRaises(ValueError):
            BenchmarkClient('http://127.0.0.1:18770', 'user', TOKEN)


class TargetSceneTests(AutomaticSceneTests):
    async def test_default_and_selection_are_manual_diagnostic_only_and_secret_free(self):
        desk = self.make_desk()
        self.assertEqual(desk.analysis.server_target, 'pc')
        self.assertFalse(desk.snapshot()['analysis_local_available'])
        with self.assertRaises(ValueError):
            await desk.command(dict(type='analysis_server_target', target='notebook'))
        desk._local_benchmark_token = TOKEN
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer') as call:
            for target in ('notebook', 'pc', 'notebook'):
                await desk.command(dict(type='analysis_server_target', target=target))
                self.assertEqual(desk.snapshot()['analysis_server_target'], target)
                self.capture(desk, self.now+.1)
            call.assert_not_called()
        self.assertEqual(self.records(desk), [])
        self.assertIsNone(desk.analysis.work)
        self.assertNotIn(TOKEN, json.dumps(desk.snapshot()))
        self.assertNotIn('127.0.0.1:18770', json.dumps(desk.snapshot()))
        for target in ('other', None, 'http://outside.test'):
            with self.assertRaises(ValueError):
                await desk.command(dict(type='analysis_server_target', target=target))
        desk.diagnostic = False
        with self.assertRaises(ValueError):
            await desk.command(dict(type='analysis_server_target', target='pc'))

    async def test_results_and_journal_keep_target_and_original_response(self):
        desk = self.make_desk()
        desk._local_benchmark_token = TOKEN
        desk.analysis.set_variant('v1')
        observation = '  Exact original\n그대로  '
        remote = dict(benchmark_prediction(), variant='v1', now=observation, generation_s=30, allowed=False)
        local = dict(remote, generation_s=5)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', return_value=remote) as pc_call, \
                patch('pc_test_app.scene_analysis.LocalBenchmarkClient.infer', return_value=local) as local_call:
            await self.collect(desk)
            await desk.analysis.work
            await desk.command(dict(type='analysis_server_target', target='notebook'))
            self.assertIsNone(desk.analysis.result)
            self.assertEqual(desk.snapshot()['analysis_measurements'], {})
            self.assertEqual(desk.snapshot()['analysis_test']['server_target'], 'pc')
            await self.collect(desk)
            await desk.analysis.work
            self.assertEqual(desk.analysis.test['status'], 'completed', repr(desk.analysis.test))
            self.assertEqual(desk.snapshot()['analysis_measurements']['v1']['generation_s'], 5)
            self.assertEqual(desk.analysis.result, local)
            await desk.command(dict(type='analysis_server_target', target='pc'))
            self.assertEqual(desk.snapshot()['analysis_measurements']['v1']['generation_s'], 30)
            self.assertEqual(desk.snapshot()['analysis_test']['server_target'], 'notebook')
            self.assertEqual(pc_call.await_count, 1)
            self.assertEqual(local_call.await_count, 1)
        rows = self.records(desk)
        self.assertEqual([row['server_target'] for row in rows], ['pc', 'pc', 'notebook', 'notebook'])
        self.assertEqual(rows[1]['response'], remote)
        self.assertEqual(rows[3]['response'], local)
        self.assertNotIn(TOKEN, json.dumps(rows))
        self.assertNotIn('Authorization', json.dumps(rows))
        self.assertNotIn('127.0.0.1:18770', json.dumps(rows))

    async def test_relay_failure_then_manual_reconnect_preserves_runtime_metadata_without_fallback(self):
        desk = self.make_desk()
        desk._local_benchmark_token = TOKEN
        desk.analysis.set_variant('v1')
        requests = []
        replies = []
        def transport(url, headers, method, body, timeout):
            requests.append(body)
            self.assertEqual(url, 'https://example.test/users/test/inference/vlm/v1/benchmark')
            self.assertEqual(headers, {'X-API-Key': 'private'})
            if len(requests) == 1:
                req = httpx.Request('POST', url)
                raise httpx.HTTPStatusError('worker disconnected', request=req,
                                           response=httpx.Response(503, request=req))
            data = dict(response(body), execution_backend='notebook', relay_s=2.375,
                        now='  Original observation\n원문 유지  ')
            replies.append(data)
            return data
        with patch('pc_test_app.benchmark_client.request', side_effect=transport), \
                patch('pc_test_app.scene_analysis.LocalBenchmarkClient.infer') as local_call:
            await self.collect(desk)
            await desk.analysis.work
            self.assertEqual(desk.analysis.test['status'], 'error')
            self.assertEqual(desk.analysis.test['error'], 'transport_error')
            self.assertIsNone(desk.analysis.result)
            self.assertNotIn('execution_backend', desk.analysis.measurements['v1'])
            self.capture(desk, self.now+30)
            await asyncio.sleep(0)
            self.assertEqual(len(requests), 1)
            await self.collect(desk)
            await desk.analysis.work
            local_call.assert_not_called()
        self.assertEqual(len(requests), 2)
        self.assertEqual(desk.analysis.result, replies[0])
        self.assertEqual(desk.analysis.measurements['v1']['execution_backend'], 'notebook')
        self.assertEqual(desk.analysis.measurements['v1']['relay_s'], 2.375)
        rows = self.records(desk)
        self.assertEqual([row['server_target'] for row in rows], ['pc']*4)
        self.assertIsNone(rows[1]['response'])
        self.assertEqual(rows[3]['response'], replies[0])

    async def test_switch_blocked_during_collection_voice_request_and_cancel_drain(self):
        desk = self.make_desk()
        desk._local_benchmark_token = TOKEN
        desk.session_task = asyncio.get_running_loop().create_future()
        with self.assertRaises(ValueError):
            await desk.command(dict(type='analysis_server_target', target='notebook'))
        desk.session_task.set_result(None)
        await desk.command(dict(type='analyze', scenario='휴식'))
        with self.assertRaises(ValueError):
            await desk.command(dict(type='analysis_server_target', target='notebook'))
        await desk.command(dict(type='cancel_analysis'))
        desk.analysis.set_variant('v1')
        release = asyncio.Event()
        async def infer(frames, variant):
            await release.wait()
            return dict(benchmark_prediction(), variant=variant, allowed=False)
        with patch('pc_test_app.scene_analysis.BenchmarkClient.infer', side_effect=infer):
            await self.collect(desk)
            with self.assertRaises(ValueError):
                await desk.command(dict(type='analysis_server_target', target='notebook'))
            await desk.command(dict(type='cancel_analysis'))
            self.assertTrue(desk.snapshot()['analysis_draining'])
            with self.assertRaises(ValueError):
                await desk.command(dict(type='analysis_server_target', target='notebook'))
            release.set()
            await desk.analysis.work
            await desk.command(dict(type='analysis_server_target', target='notebook'))
        self.assertIsNone(desk.analysis.result)
        self.assertEqual(desk.snapshot()['analysis_measurements'], {})
        rows = self.records(desk)
        self.assertTrue(all(row['server_target'] == 'pc' for row in rows))
        self.assertTrue(all(row['response'] is None for row in rows if row['event'] == 'result'))


def load_tests(loader, tests, pattern):
    suite = loader.loadTestsFromTestCase(LocalTransportTests)
    suite.addTests(TargetSceneTests(name) for name in TargetSceneTests.__dict__ if name.startswith('test_'))
    return suite
