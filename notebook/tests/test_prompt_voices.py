"""Prompt voice contract checks with MockTransport; no remote requests."""
import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID

import httpx

from pc_test_app import prompt_voices as prompts
from pc_test_app.voice_library import VoiceLibraryError


REQUEST_ID = '12345678-1234-4234-8234-123456789abc'
CREATE = dict(request_id=REQUEST_ID, name='  시험 이름 ', prompt='차분한 목소리\n원문 유지 ')


def record(*, status='ready', identifier=REQUEST_ID, voice='voice_synthetic', **changes):
    value = dict(CREATE, request_id=identifier, voice_id=voice, status=status,
        created_at='2026-12-02T00:00:00Z', updated_at='2026-12-02T00:00:01+00:00', error=None)
    value.update(changes)
    return value


def listing(voices=None, requests=None):
    return dict(voices=[] if voices is None else voices,
                requests=[] if requests is None else requests, limits=dict(prompts.LIMITS))


def config(**changes):
    values = dict(memory_server_url='https://relay.example', memory_user_id='synthetic/user',
                  memory_api_key='synthetic-key')
    values.update(changes)
    return SimpleNamespace(**values)


class PromptVoiceValidationTests(unittest.TestCase):
    def test_request_uuid_canonicalization_and_invalid_values(self):
        for value in (REQUEST_ID, REQUEST_ID.upper(), REQUEST_ID.replace('-', '').upper()):
            self.assertEqual(prompts.request_id(value), REQUEST_ID)
        for value in (None, True, '', 'invalid', '{' + REQUEST_ID + '}',
                      'urn:uuid:' + REQUEST_ID, ' ' + REQUEST_ID, REQUEST_ID + '\n'):
            with self.subTest(value=value), self.assertRaises(VoiceLibraryError):
                prompts.request_id(value)

    def test_prompt_id_uses_confirmed_shared_grammar(self):
        for value in ('voice_a', 'voice_Aa0_-', 'voice_' + 'x' * 240):
            self.assertEqual(prompts.voice_id(value), value)
        for value in ('v', 'voice_', 'voice_한글', 'voice_x/y', 'voice_' + 'x' * 241, {}, True):
            with self.subTest(value=value), self.assertRaises(VoiceLibraryError):
                prompts.voice_id(value)

    def test_creation_preserves_original_text_and_uses_canonical_uuid(self):
        value = dict(CREATE, request_id=REQUEST_ID.replace('-', '').upper())
        self.assertEqual(prompts.creation(value), CREATE)
        self.assertNotEqual(value['request_id'], REQUEST_ID)
        for key, text in (('name', 'n' * 256), ('prompt', '가' * 2000)):
            self.assertEqual(prompts.creation(dict(CREATE, **{key: text}))[key], text)

    def test_creation_rejects_bad_fields_lengths_and_unicode(self):
        for value in (dict(CREATE, other='bad'), dict(CREATE, name=''), dict(CREATE, name=' '),
                      dict(CREATE, name='n' * 257), dict(CREATE, prompt='p' * 2001),
                      dict(CREATE, prompt=None)):
            with self.subTest(value=value), self.assertRaises(VoiceLibraryError):
                prompts.creation(value)
        for key in ('name', 'prompt'):
            with self.assertRaises(VoiceLibraryError) as caught:
                prompts.creation(dict(CREATE, **{key: '\ud800'}))
            self.assertEqual(caught.exception.status, 422)

    def test_record_normalizes_uuid_projects_fields_and_redacts_error(self):
        source = record(identifier=REQUEST_ID.replace('-', '').upper(), extra_secret='must not escape')
        result = prompts.record(source)
        self.assertEqual(result['request_id'], REQUEST_ID)
        self.assertNotIn('extra_secret', result)
        self.assertEqual(result['name'], CREATE['name'])
        self.assertEqual(result['prompt'], CREATE['prompt'])
        for error in ('private error https://private.example', {'message': 'private'}, 5, 'x' * 81):
            result = prompts.record(record(status='failed', voice=None, error=error))
            self.assertEqual(result['error'], 'prompt_voice_processing_error')
        self.assertEqual(prompts.record(record(status='outcome_unknown', voice=None,
                                               error='provider_timeout'))['error'], 'provider_timeout')

    def test_record_states_and_required_voice_identity(self):
        for status in prompts.STATUSES:
            voice = None if status in ('creating', 'failed', 'outcome_unknown') else 'voice_synthetic'
            self.assertEqual(prompts.record(record(status=status, voice=voice))['status'], status)
        for status in ('ready', 'deleting', 'delete_failed', 'delete_unknown', 'deleted'):
            with self.subTest(status=status), self.assertRaises(VoiceLibraryError):
                prompts.record(record(status=status, voice=None))
        for bad in (record(status=[]), record(status='unknown'), record(status='creating'),
                    record(status='creating', voice=None, error='provider_failure')):
            with self.subTest(bad=bad), self.assertRaises(VoiceLibraryError):
                prompts.record(bad)

    def test_record_requires_utc_timestamps_and_complete_fields(self):
        for value in ('2026-12-02T00:00:00', '2026-12-02', 'invalid', '2026-12-02T09:00:00+09:00', None):
            with self.subTest(value=value), self.assertRaises(VoiceLibraryError):
                prompts.record(record(updated_at=value))
        value = record()
        del value['error']
        with self.assertRaises(VoiceLibraryError):
            prompts.record(value)

    def test_listing_accepts_uncapped_request_history_and_strict_limits(self):
        requests = [record(status='failed', voice=None, identifier=str(UUID(int=index))) for index in range(101)]
        result = prompts.listing(listing(requests=requests))
        self.assertEqual(len(result['requests']), 101)
        for key in prompts.LIMITS:
            for invalid in (None, True, 1.5, -1, prompts.LIMITS[key] + 1):
                bad = listing()
                bad['limits'][key] = invalid
                with self.subTest(key=key, invalid=invalid), self.assertRaises(VoiceLibraryError):
                    prompts.listing(bad)

    def test_listing_rejects_duplicate_canonical_ids_and_wrong_partitions(self):
        for value in (
            listing(voices=[record(), record(identifier=REQUEST_ID.upper())]),
            listing(voices=[record(), record(identifier=str(UUID(int=7)))]),
            listing(voices=[record(status='creating', voice=None)]),
            listing(voices=[record(status='deleted')]),
            listing(requests=[record()]),
            listing(voices=[record()], requests=[record(status='failed', voice=None)]),
        ):
            with self.subTest(value=value), self.assertRaises(VoiceLibraryError):
                prompts.listing(value)

    def test_config_strict_https_no_credentials_query_fragment_or_header_injection(self):
        for base in ('http://relay.example', 'https://u:secret@relay.example', 'https://relay.example?',
                     'https://relay.example#', 'https://relay.example:bad', 'https://relay.example\n',
                     'https://\ud800', None):
            with self.subTest(base=base), self.assertRaisesRegex(VoiceLibraryError, '^prompt_voice_config_error$'):
                prompts.PromptVoiceClient(config(memory_server_url=base))
        for changes in ({'memory_api_key': 'key\nsecret'}, {'memory_api_key': None},
                        {'memory_user_id': '..'}, {'memory_user_id': '\ud800'}):
            with self.subTest(changes=changes), self.assertRaises(VoiceLibraryError):
                prompts.PromptVoiceClient(config(**changes))


class Chunks(httpx.AsyncByteStream):
    def __init__(self, values):
        self.values = values
        self.iterations = 0
        self.closed = False

    async def __aiter__(self):
        for value in self.values:
            self.iterations += 1
            yield value

    async def aclose(self):
        self.closed = True


class PromptVoiceClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.handler = lambda request: httpx.Response(200, json=record())
        async def capture(request):
            self.requests.append(request)
            result = self.handler(request)
            return await result if asyncio.iscoroutine(result) else result
        self.client = prompts.PromptVoiceClient(config(), transport=httpx.MockTransport(capture))

    async def test_list_auth_user_path_and_no_environment_proxy(self):
        self.handler = lambda request: httpx.Response(200, json=listing(voices=[record()]))
        with patch.object(prompts.httpx, 'AsyncClient', wraps=httpx.AsyncClient) as client_type:
            result = await self.client.list()
        self.assertEqual(result['voices'], [record()])
        self.assertEqual(self.requests[0].headers['X-API-Key'], 'synthetic-key')
        self.assertEqual(self.requests[0].url.raw_path, b'/users/synthetic%2Fuser/live/voices')
        self.assertEqual(self.requests[0].method, 'GET')
        self.assertFalse(client_type.call_args.kwargs['trust_env'])
        self.assertFalse(client_type.call_args.kwargs['follow_redirects'])

    async def test_create_once_returns_async_record_without_poll_or_new_nonce(self):
        expected = record(status='creating', voice=None)
        self.handler = lambda request: httpx.Response(202, json=expected)
        result = await self.client.create(dict(CREATE, request_id=REQUEST_ID.replace('-', '').upper()))
        self.assertEqual(result, expected)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0].method, 'POST')
        self.assertEqual(json.loads(self.requests[0].content), CREATE)

    async def test_create_never_retries_after_uncertain_timeout(self):
        def timeout(request):
            raise httpx.ReadTimeout('private upstream detail', request=request)
        self.handler = timeout
        with self.assertRaisesRegex(VoiceLibraryError, '^prompt_voice_unavailable$') as caught:
            await self.client.create(CREATE)
        self.assertEqual(caught.exception.status, 503)
        self.assertFalse(hasattr(caught.exception, 'provider_not_dispatched'))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(json.loads(self.requests[0].content)['request_id'], REQUEST_ID)

    async def test_create_cancellation_preserves_nonce_and_never_retries(self):
        entered = asyncio.Event()
        async def blocked(request):
            entered.set()
            await asyncio.Event().wait()
        self.handler = blocked
        task = asyncio.create_task(self.client.create(CREATE))
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(json.loads(self.requests[0].content)['request_id'], REQUEST_ID)

    async def test_create_checks_original_name_prompt_and_request_id(self):
        for changes in ({'name': CREATE['name'].strip()}, {'prompt': 'changed'},
                        {'request_id': str(UUID(int=2))}):
            self.handler = lambda request, changes=changes: httpx.Response(202, json=record(**changes))
            with self.subTest(changes=changes), self.assertRaisesRegex(VoiceLibraryError, '^invalid_prompt_voice_response$'):
                await self.client.create(CREATE)

    async def test_get_request_canonical_path_and_matching_id(self):
        result = await self.client.get_request(REQUEST_ID.replace('-', '').upper())
        self.assertEqual(result['request_id'], REQUEST_ID)
        self.assertTrue(self.requests[0].url.path.endswith('/requests/' + REQUEST_ID))
        self.handler = lambda request: httpx.Response(200, json=record(identifier=str(UUID(int=2))))
        with self.assertRaisesRegex(VoiceLibraryError, '^invalid_prompt_voice_response$'):
            await self.client.get_request(REQUEST_ID)

    async def test_delete_matches_voice_identity_without_auto_retry(self):
        self.handler = lambda request: httpx.Response(202, json=record(status='deleting'))
        result = await self.client.delete('voice_synthetic')
        self.assertEqual(result['status'], 'deleting')
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0].method, 'DELETE')
        self.assertTrue(self.requests[0].url.path.endswith('/voice_synthetic'))
        self.handler = lambda request: httpx.Response(200, json=record(voice='voice_other', status='deleted'))
        with self.assertRaises(VoiceLibraryError):
            await self.client.delete('voice_synthetic')

    async def test_invalid_unicode_or_creation_never_reaches_transport(self):
        for value in (dict(CREATE, prompt='\ud800'), dict(CREATE, request_id='invalid')):
            with self.assertRaises(VoiceLibraryError):
                await self.client.create(value)
        self.assertEqual(self.requests, [])

    async def test_redirect_never_forwards_credentials_to_location(self):
        self.handler = lambda request: httpx.Response(307, headers={'Location': 'https://other.example/secret'},
                                                    text='private detail')
        with self.assertRaisesRegex(VoiceLibraryError, '^prompt_voice_service_error$'):
            await self.client.create(CREATE)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0].url.host, 'relay.example')

    async def test_fixed_error_codes_never_expose_upstream_body(self):
        expected = {401: ('prompt_voice_auth_error', 401), 409: ('prompt_voice_conflict', 409),
                    422: ('invalid_prompt_voice_request', 422), 429: ('prompt_voice_limit', 429),
                    500: ('prompt_voice_service_error', 502)}
        for status, (code, mapped) in expected.items():
            self.handler = lambda request, status=status: httpx.Response(status, text='synthetic-key private detail')
            with self.subTest(status=status), self.assertRaises(VoiceLibraryError) as caught:
                await self.client.create(CREATE)
            self.assertEqual(str(caught.exception), code)
            self.assertEqual(caught.exception.status, mapped)
        self.assertEqual(len(self.requests), len(expected))

    async def test_duplicate_nonfinite_nonobject_and_invalid_utf8_response_rejected(self):
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e999}', b'[]', b'\xff', b'not json'):
            self.handler = lambda request, raw=raw: httpx.Response(200, content=raw)
            with self.subTest(raw=raw), self.assertRaisesRegex(VoiceLibraryError, '^invalid_prompt_voice_response$'):
                await self.client.list()

    async def test_response_stream_stops_after_size_limit_and_closes(self):
        stream = Chunks([b' ' * (64 * 1024)] * 20)
        self.handler = lambda request: httpx.Response(200, stream=stream)
        with self.assertRaisesRegex(VoiceLibraryError, '^invalid_prompt_voice_response$'):
            await self.client.list()
        self.assertLess(stream.iterations, 20)
        self.assertTrue(stream.closed)
        self.assertEqual(len(self.requests), 1)

    async def test_exact_confirmed_post_status_detail_pairs_only_add_safe_flag(self):
        pairs = {
            401: ['API key required. Pass X-API-Key header.', 'Invalid API key.'],
            403: ['Live is not enabled for this account.', 'live_voice_creation_not_enabled'],
            413: ['live_voice_request_too_large'],
            422: ['invalid_voice_request', 'invalid_request_id', 'invalid_voice_name', 'invalid_voice_prompt', 'invalid_user'],
            409: ['live_voice_limit_reached', 'voice_creation_in_progress'],
        }
        codes = {401: 'prompt_voice_auth_error', 403: 'prompt_voice_auth_error',
                 413: 'prompt_voice_too_large', 422: 'invalid_prompt_voice_request', 409: 'prompt_voice_conflict'}
        for status, details in pairs.items():
            for detail in details:
                self.handler = lambda request, status=status, detail=detail: httpx.Response(status, json={'detail': detail})
                with self.subTest(status=status, detail=detail), self.assertRaises(VoiceLibraryError) as caught:
                    await self.client.create(CREATE)
                self.assertIs(caught.exception.provider_not_dispatched, True)
                self.assertEqual(caught.exception.status, status)
                self.assertEqual(str(caught.exception), codes[status])
        self.assertEqual(len(self.requests), 12)

    async def test_near_match_wrong_status_and_non_string_details_never_prove_dispatch(self):
        cases = [
            (401, 'Invalid API key. '), (403, 'live_voice_creation_not_enabled\n'),
            (409, 'LIVE_VOICE_LIMIT_REACHED'), (422, {'code': 'invalid_voice_request'}),
            (413, ['live_voice_request_too_large']), (422, None),
            (400, 'invalid_voice_request'), (429, 'live_voice_limit_reached'),
            (404, 'Invalid API key.'), (500, 'invalid_voice_request'),
            (503, 'live_voice_creation_not_enabled'), (409, 'invalid_voice_request'),
            (401, 'live_voice_limit_reached'),
        ]
        for status, detail in cases:
            self.handler = lambda request, status=status, detail=detail: httpx.Response(status, json={'detail': detail})
            with self.subTest(status=status, detail=detail), self.assertRaises(VoiceLibraryError) as caught:
                await self.client.create(CREATE)
            self.assertFalse(hasattr(caught.exception, 'provider_not_dispatched'))
        self.assertEqual(len(self.requests), len(cases))

    async def test_non_json_duplicate_and_nonfinite_error_bodies_keep_original_error_without_flag(self):
        for raw in (b'not json', b'\xff', b'[]', b'{}',
                    b'{"detail":"invalid_voice_request","detail":"invalid_voice_request"}',
                    b'{"detail":"invalid_voice_request","extra":NaN}',
                    b'{"detail":"invalid_voice_request","extra":1e999}'):
            self.handler = lambda request, raw=raw: httpx.Response(422, content=raw)
            with self.subTest(raw=raw), self.assertRaises(VoiceLibraryError) as caught:
                await self.client.create(CREATE)
            self.assertEqual(str(caught.exception), 'invalid_prompt_voice_request')
            self.assertEqual(caught.exception.status, 422)
            self.assertFalse(hasattr(caught.exception, 'provider_not_dispatched'))

    async def test_error_body_size_or_read_failure_never_sets_flag_or_changes_http_error(self):
        stream = Chunks([b' ' * (64 * 1024)] * 20)
        self.handler = lambda request: httpx.Response(403, stream=stream)
        with self.assertRaises(VoiceLibraryError) as caught:
            await self.client.create(CREATE)
        self.assertEqual(str(caught.exception), 'prompt_voice_auth_error')
        self.assertEqual(caught.exception.status, 403)
        self.assertFalse(hasattr(caught.exception, 'provider_not_dispatched'))
        self.assertLess(stream.iterations, 20)
        self.assertTrue(stream.closed)
        class FailedBody(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'{"detail":'
                raise httpx.ReadTimeout('private upstream detail')
        self.handler = lambda request: httpx.Response(401, stream=FailedBody())
        with self.assertRaises(VoiceLibraryError) as caught:
            await self.client.create(CREATE)
        self.assertEqual(caught.exception.status, 401)
        self.assertFalse(hasattr(caught.exception, 'provider_not_dispatched'))

    async def test_confirmed_error_text_on_get_or_delete_never_sets_post_only_flag(self):
        self.handler = lambda request: httpx.Response(403, json={'detail': 'Live is not enabled for this account.'})
        for operation in (lambda: self.client.list(), lambda: self.client.get_request(REQUEST_ID),
                          lambda: self.client.delete('voice_synthetic')):
            with self.assertRaises(VoiceLibraryError) as caught:
                await operation()
            self.assertFalse(hasattr(caught.exception, 'provider_not_dispatched'))

    async def test_failed_provider_outcome_after_202_is_a_record_not_pre_dispatch_flag(self):
        self.handler = lambda request: httpx.Response(202, json=record(status='creating', voice=None))
        self.assertEqual((await self.client.create(CREATE))['status'], 'creating')
        failed = record(status='failed', voice=None, error='provider_invalid_request')
        self.handler = lambda request: httpx.Response(200, json=failed)
        result = await self.client.get_request(REQUEST_ID)
        self.assertEqual(result, failed)
        self.assertNotIn('provider_not_dispatched', result)


if __name__ == '__main__':
    unittest.main()
