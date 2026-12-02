"""P5 client tests: no network, personal data, or model calls."""
from __future__ import annotations

import asyncio
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from uuid import UUID

from src.memory_server_client import MemoryContextUnavailable, MemoryServerClient


TURNS = [{"role": "user", "text": "테스트 일정은 다음 주야."},
         {"role": "assistant", "text": "테스트 대답."}]


def acknowledge(url, payload, **kwargs):
    return {"session_id": payload["client_session_id"],
            "memory_queue": {"enqueued": payload["enqueue_memory"]}}


class BatchClientTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.client = MemoryServerClient("https://example.invalid/", "account", "credential",
                                         outbox_directory=self.directory.name)

    def files(self):
        return list(Path(self.directory.name).rglob("*.json"))

    def test_automatic_save_enqueues_raw_then_checks_threshold(self):
        calls = []
        def post(url, payload, **kwargs):
            calls.append((url, payload, kwargs))
            if url.endswith('/sessions'):
                return acknowledge(url, payload)
            return {"status": "waiting", "pending_count": 1}
        with patch.object(MemoryServerClient, '_post_json', side_effect=post):
            result = asyncio.run(self.client.save_session(TURNS, extract=True))
        self.assertEqual(calls[0][0], 'https://example.invalid/users/account/sessions')
        self.assertTrue(calls[0][1]['enqueue_memory'])
        self.assertEqual(calls[0][1]['turns'], TURNS)
        UUID(calls[0][1]['client_session_id'])
        self.assertEqual(calls[1][0], 'https://example.invalid/users/account/memory-pending/flush')
        self.assertEqual(calls[1][1], {'force': False})
        self.assertEqual(calls[1][2], {'timeout_seconds': 900})
        self.assertEqual(result['extract_result']['status'], 'waiting')
        self.assertEqual(self.files(), [])

    def test_raw_only_never_enqueues_or_flushes(self):
        with patch.object(MemoryServerClient, '_post_json', side_effect=acknowledge) as post:
            asyncio.run(self.client.save_session(TURNS, extract=False))
        self.assertEqual(post.call_count, 1)
        self.assertFalse(post.call_args.args[1]['enqueue_memory'])
        self.assertEqual(self.files(), [])

    def test_assistant_only_is_raw_archive_without_p5_count(self):
        with patch.object(MemoryServerClient, '_post_json', side_effect=acknowledge) as post:
            asyncio.run(self.client.save_session([TURNS[1]], extract=True))
        post.assert_called_once()
        self.assertFalse(post.call_args.args[1]['enqueue_memory'])
        self.assertEqual(self.files(), [])

    def test_immediate_organize_uses_explicit_date_and_force(self):
        def reply(url, payload, **kwargs):
            return acknowledge(url, payload) if url.endswith('/sessions') else {'status': 'saved'}
        with patch.object(MemoryServerClient, '_post_json', side_effect=reply) as post:
            asyncio.run(self.client.request_organize_now('test', '2026-10-01'))
        self.assertEqual(post.call_args_list[0].args[1]['session_date'], '2026-10-01')
        self.assertEqual(post.call_args_list[1].args[1], {'force': True})

    def test_organize_without_new_turns_flushes_existing_pending_only(self):
        with patch.object(MemoryServerClient, '_post_json', return_value={'status': 'saved'}) as post:
            asyncio.run(self.client.request_organize_now('', '2026-10-01'))
        post.assert_called_once()
        self.assertTrue(post.call_args.args[0].endswith('/memory-pending/flush'))
        self.assertEqual(post.call_args.args[1], {'force': True})
        self.assertEqual(self.files(), [])

    def test_network_failure_blocks_pack_but_verification_remains_false(self):
        with patch.object(MemoryServerClient, '_get_json', side_effect=RuntimeError('offline')):
            with self.assertRaises(MemoryContextUnavailable):
                asyncio.run(self.client.get_memory_pack())
            self.assertFalse(asyncio.run(self.client.verify()))

    def test_outbox_io_failure_blocks_pack_instead_of_context_fallback(self):
        with patch.object(MemoryServerClient, '_recover_uploads', side_effect=PermissionError('blocked')), \
             patch.object(MemoryServerClient, '_get_json') as get:
            with self.assertRaises(MemoryContextUnavailable):
                asyncio.run(self.client.get_memory_pack())
        get.assert_not_called()

    def test_lost_ack_restart_reuses_id_date_and_mode_before_pack(self):
        with patch.object(MemoryServerClient, '_post_json', side_effect=RuntimeError('lost ack')) as post:
            with self.assertRaises(RuntimeError):
                asyncio.run(self.client.save_session(TURNS, extract=True, session_date='2026-10-01'))
        first_payload = post.call_args.args[1]
        self.assertEqual(len(self.files()), 1)
        self.assertNotIn('credential', self.files()[0].read_text(encoding='utf-8'))
        restarted = MemoryServerClient('https://example.invalid', 'account', 'new credential',
                                        outbox_directory=self.directory.name)
        with patch.object(MemoryServerClient, '_post_json', side_effect=acknowledge) as post, \
             patch.object(MemoryServerClient, '_get_json', return_value={'text': 'pack and pending'}) as get:
            result = asyncio.run(restarted.get_memory_pack())
        self.assertEqual(post.call_count, 1)  # Recovery never calls the LLM flush endpoint.
        self.assertEqual(post.call_args.args[1], first_payload)
        get.assert_called_once()
        self.assertEqual(result['text'], 'pack and pending')
        self.assertEqual(self.files(), [])

    def test_flush_failure_does_not_reupload_acknowledged_raw(self):
        def reply(url, payload, **kwargs):
            if url.endswith('/sessions'):
                return acknowledge(url, payload)
            raise RuntimeError('flush')
        with patch.object(MemoryServerClient, '_post_json', side_effect=reply) as post:
            with self.assertRaises(RuntimeError):
                asyncio.run(self.client.save_session(TURNS, extract=True))
        self.assertEqual(post.call_count, 2)
        self.assertEqual(self.files(), [])  # Server queue is durable; no raw duplicate after restart.
        with patch.object(MemoryServerClient, '_post_json') as post, \
             patch.object(MemoryServerClient, '_get_json', return_value={'text': 'pending'}):
            asyncio.run(self.client.get_memory_pack())
        post.assert_not_called()

    def test_recovery_is_account_and_server_isolated(self):
        with patch.object(MemoryServerClient, '_post_json', side_effect=RuntimeError('offline')):
            with self.assertRaises(RuntimeError):
                asyncio.run(self.client.save_session(TURNS, extract=False))
        for url, user in [('https://example.invalid', 'other'), ('https://other.invalid', 'account')]:
            other = MemoryServerClient(url, user, 'key', outbox_directory=self.directory.name)
            with patch.object(MemoryServerClient, '_post_json') as post, \
                 patch.object(MemoryServerClient, '_get_json', return_value={'text': 'pack'}):
                asyncio.run(other.get_memory_pack())
            post.assert_not_called()
        self.assertEqual(len(self.files()), 1)

    def test_missing_raw_ack_retains_upload(self):
        with patch.object(MemoryServerClient, '_post_json', return_value={}) as post:
            with self.assertRaises(RuntimeError):
                asyncio.run(self.client.save_session(TURNS, extract=True))
        post.assert_called_once()
        self.assertEqual(len(self.files()), 1)

    def test_recovery_failure_blocks_context_and_preserves_both_old_and_new(self):
        with patch.object(MemoryServerClient, '_post_json', side_effect=RuntimeError('offline')):
            with self.assertRaises(RuntimeError):
                asyncio.run(self.client.save_session(TURNS, extract=True))
            with self.assertRaises(MemoryContextUnavailable):
                asyncio.run(self.client.save_session(TURNS, extract=True))
            with patch.object(MemoryServerClient, '_get_json') as get:
                with self.assertRaises(MemoryContextUnavailable):
                    asyncio.run(self.client.get_memory_pack())
                get.assert_not_called()
        self.assertEqual(len(self.files()), 2)

    def test_http_context_errors_are_distinct_from_generic_errors(self):
        for status, code, error_type in [(409, 'memory_context_too_large', MemoryContextUnavailable),
                                         (503, 'memory_snapshot_retry', MemoryContextUnavailable),
                                         (503, 'memory_queue_unavailable', MemoryContextUnavailable),
                                         (401, 'invalid_key', RuntimeError)]:
            body = BytesIO(json.dumps({'detail': {'code': code}}).encode())
            error = HTTPError('https://example.invalid', status, 'error', {}, body)
            with patch('src.memory_server_client.urlopen', side_effect=error):
                with self.assertRaises(error_type):
                    self.client._get_json('https://example.invalid')

    def test_paths_encode_account_and_ignore_legacy_character(self):
        client = MemoryServerClient('https://example.invalid/', 'account /?#', 'key',
                                      outbox_directory=self.directory.name)
        with patch.object(MemoryServerClient, '_post_json', return_value={'status': 'waiting'}) as post:
            asyncio.run(client.flush_pending('study /?#'))
        self.assertEqual(post.call_args.args[0], 'https://example.invalid/users/account%20%2F%3F%23/memory-pending/flush')

    def test_recovery_is_bounded_and_never_loads_incomplete_context(self):
        for index in range(6):
            payload = dict(client_session_id=str(UUID(int=index + 1)), session_date='2026-10-01',
                           character_id='study', turns=TURNS, enqueue_memory=True)
            self.client._persist_upload(payload)
        with patch.object(MemoryServerClient, '_post_json', side_effect=acknowledge) as post, \
             patch.object(MemoryServerClient, '_get_json') as get:
            with self.assertRaises(MemoryContextUnavailable):
                asyncio.run(self.client.get_memory_pack())
        self.assertEqual(post.call_count, 5)
        get.assert_not_called()
        self.assertEqual(len(self.files()), 1)

    def test_replay_preserves_saved_order_instead_of_uuid_lexical_order(self):
        for index, id_number in enumerate([8, 2, 1]):
            payload = dict(client_session_id=str(UUID(int=id_number)), session_date='2026-10-01',
                           character_id='study', turns=TURNS, enqueue_memory=False)
            path = self.client._persist_upload(payload)
            os.utime(path, (100 + index, 100 + index))
        with patch.object(MemoryServerClient, '_post_json', side_effect=acknowledge) as post, \
             patch.object(MemoryServerClient, '_get_json', return_value={'text': 'pack'}):
            asyncio.run(self.client.get_memory_pack())
        self.assertEqual([UUID(call.args[1]['client_session_id']).int for call in post.call_args_list], [8, 2, 1])
        self.assertTrue(all(call.args[1]['enqueue_memory'] is False for call in post.call_args_list))

    def test_corrupt_outbox_is_preserved_and_blocks_context(self):
        self.client._outbox().mkdir(parents=True)
        path = self.client._outbox() / 'broken.json'
        path.write_text('{broken', encoding='utf-8')
        with patch.object(MemoryServerClient, '_post_json') as post, \
             patch.object(MemoryServerClient, '_get_json') as get:
            with self.assertRaises(MemoryContextUnavailable):
                asyncio.run(self.client.get_memory_pack())
        post.assert_not_called()
        get.assert_not_called()
        self.assertTrue(path.exists())

    def test_wrong_uuid_or_missing_queue_receipt_keeps_outbox(self):
        def missing_queue(url, payload, **kwargs):
            return {'session_id': payload['client_session_id']}
        def wrong_queue(url, payload, **kwargs):
            return {'session_id': payload['client_session_id'], 'memory_queue': {'enqueued': False}}
        def wrong_id(url, payload, **kwargs):
            return {'session_id': str(UUID(int=1)), 'memory_queue': {'enqueued': True}}
        for reply in [missing_queue, wrong_queue, wrong_id]:
            with self.subTest(reply=reply.__name__), tempfile.TemporaryDirectory() as directory:
                client = MemoryServerClient('https://example.invalid', 'u', 'key', outbox_directory=directory)
                with patch.object(MemoryServerClient, '_post_json', side_effect=reply) as post:
                    with self.assertRaises(RuntimeError):
                        asyncio.run(client.save_session(TURNS, extract=True))
                post.assert_called_once()
                self.assertEqual(len(list(Path(directory).rglob('*.json'))), 1)


if __name__ == '__main__':
    unittest.main()
