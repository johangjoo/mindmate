import asyncio
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave

from server.voice_profiles import VoiceService, VoiceProfileError, owner_key


AUDIO = b'RIFF' + b'\x00' * 4 + b'WAVE' + b'fixture'


def transcriber(directory):
    audio = Path(directory) / 'reference.wav'
    with wave.open(str(audio), 'wb') as stream:
        stream.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
        stream.writeframes(b'\xe8\x03' * 72000)
    return dict(transcript='fixture transcript', duration_s=3,
                audio_sha256=hashlib.sha256(audio.read_bytes()).hexdigest())


class ProfileTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.service = VoiceService(self.tmp.name, transcriber)
        await self.service.start()

    async def asyncTearDown(self):
        await self.service.shutdown()
        self.tmp.cleanup()

    async def create(self, user='alice'):
        voice = await self.service.submit(user, 'sample', AUDIO)
        self.assertEqual(voice['status'], 'processing')
        for _ in range(100):
            voice = self.service.get(user, voice['voice_id'])
            if voice['status'] != 'processing':
                return voice
            await asyncio.sleep(.01)
        self.fail('mock processing did not finish')

    async def test_review_confirmation_selection_immutable_revision(self):
        voice = await self.create()
        voice_id = voice['voice_id']
        self.assertEqual((voice['status'], voice['revision']), ('review', 0))
        with self.assertRaises(VoiceProfileError):
            self.service.select('alice', dict(voice_id=voice_id, revision=1, tts_model='qwen-0.6b'))
        ready = self.service.confirm('alice', voice_id, 'first confirmed text')
        choice = dict(voice_id=voice_id, revision=1, tts_model='qwen-0.6b')
        self.assertEqual(self.service.select('alice', choice), choice)
        revision = Path(self.tmp.name) / owner_key('alice') / voice_id / 'revisions/1.json'
        first_bytes = revision.read_bytes()
        audio = revision.parent.parent / 'reference.wav'
        first_audio = audio.read_bytes()
        second = self.service.confirm('alice', voice_id, 'second confirmed text')
        self.assertEqual((ready['revision'], second['revision']), (1, 2))
        self.assertEqual(revision.read_bytes(), first_bytes)
        self.assertEqual(audio.read_bytes(), first_audio)
        self.assertEqual(self.service.get_selection('alice'), choice)
        self.assertEqual(self.service.resolve_reference('alice', voice_id, 1)['revision'], 1)
        with self.assertRaises(VoiceProfileError) as stale:
            self.service.resolve_reference('alice', voice_id, 1, current_only=True)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(self.service.resolve_reference('alice', voice_id, 2, current_only=True)['revision'], 2)
        with self.assertRaises(VoiceProfileError) as error:
            self.service.select('alice', choice)
        self.assertEqual(error.exception.code, 'revision_conflict')
        self.assertEqual(self.service.list('alice')['supported_models'], ['qwen-0.6b', 'qwen-1.7b'])

    async def test_owner_isolation_and_no_private_path_in_public_metadata(self):
        voice = await self.create()
        for foreign in ('bob', '../../alice'):
            with self.assertRaises(VoiceProfileError) as error:
                self.service.get(foreign, voice['voice_id'])
            self.assertEqual(error.exception.status_code, 404)
        for malicious in ('../meta.json', 'A' * 32, 'a' * 31, ''):
            with self.assertRaises(VoiceProfileError):
                self.service.get('alice', malicious)
        serialized = json.dumps(self.service.list('alice'))
        self.assertNotIn(self.tmp.name, serialized)
        self.assertNotIn(owner_key('alice'), serialized)
        self.assertNotIn('audio_sha256', serialized)

    async def test_selection_persists_and_delete_clears_it(self):
        voice = await self.create()
        self.service.confirm('alice', voice['voice_id'], 'confirmed')
        choice = dict(voice_id=voice['voice_id'], revision=1, tts_model='qwen-1.7b')
        self.service.select('alice', choice)
        await self.service.shutdown()
        self.service = VoiceService(self.tmp.name, transcriber)
        await self.service.start()
        self.assertEqual(self.service.get_selection('alice'), choice)
        self.service.delete('alice', voice['voice_id'])
        self.assertEqual(self.service.list('alice')['voices'], [])
        self.assertIsNone(self.service.get_selection('alice'))
        with self.assertRaises(VoiceProfileError):
            self.service.resolve_reference('alice', voice['voice_id'], 1)

    async def test_concurrent_preferences_compare_saved_version(self):
        barrier = threading.Barrier(2)
        def save(preset):
            barrier.wait(timeout=3)
            try:
                return self.service.save_preferences('alice', dict(expected_version=0,
                    preference={'mode':'realtime','voice':preset}))
            except VoiceProfileError as exc:
                return exc.status_code
        outcomes = await asyncio.gather(*(asyncio.to_thread(save, preset) for preset in ('ash', 'cedar')))
        self.assertEqual(outcomes.count(409), 1)
        snapshot = self.service.preferences('alice')
        self.assertIn(snapshot, outcomes)
        self.assertEqual(snapshot['version'], 1)

    async def test_failed_file_commit_preserves_active_output_and_revision(self):
        saved = self.service.save_preferences('alice', dict(expected_version=0,
            preference={'mode':'realtime','voice':'ash'}))
        with patch('server.voice_profiles.os.replace', side_effect=OSError('fixture')), self.assertRaises(OSError):
            self.service.save_preferences('alice', dict(expected_version=saved['version'],
                preference={'mode':'realtime','voice':'sage'}))
        restarted = VoiceService(self.tmp.name, transcriber)
        self.assertEqual(restarted.preferences('alice'), saved)
        self.assertFalse(list(Path(self.tmp.name).rglob('*.tmp')))

    async def test_japanese_transcript_language_revision_and_selection_survive_restart(self):
        original_text = '今日はいい天気ですね。'
        def japanese(directory):
            return dict(transcriber(directory), transcript=original_text, detected_language='ja')
        self.service.transcriber = japanese
        voice = await self.create()
        self.assertEqual((voice['transcript'], voice['detected_language']), (original_text, 'ja'))
        ready = self.service.confirm('alice', voice['voice_id'], original_text)
        self.assertEqual(ready['detected_language'], 'ja')
        choice = dict(voice_id=voice['voice_id'], revision=1, tts_model='qwen-1.7b')
        self.service.select('alice', choice)
        directory = Path(self.tmp.name) / owner_key('alice') / voice['voice_id']
        revision = directory / 'revisions/1.json'
        first_bytes = revision.read_bytes()
        saved = json.loads(first_bytes)
        self.assertEqual((saved['transcript'], saved['detected_language']), (original_text, 'ja'))
        self.assertIn(original_text.encode('utf-8'), first_bytes)
        self.service.confirm('alice', voice['voice_id'], original_text + '散歩に行きましょう。')
        self.assertEqual(revision.read_bytes(), first_bytes)
        await self.service.shutdown()
        self.service = VoiceService(self.tmp.name, transcriber)
        await self.service.start()
        restored = self.service.get('alice', voice['voice_id'])
        self.assertEqual(restored['detected_language'], 'ja')
        self.assertEqual(self.service.get_selection('alice'), choice)
        self.assertEqual(self.service.resolve_reference('alice', voice['voice_id'], 1)['revision'], 1)

    async def test_old_reference_without_language_remains_usable(self):
        voice = await self.create()
        self.assertIsNone(voice['detected_language'])
        self.service.confirm('alice', voice['voice_id'], '기존 대사')
        directory = Path(self.tmp.name) / owner_key('alice') / voice['voice_id']
        for path in (directory / 'meta.json', directory / 'revisions/1.json'):
            value = json.loads(path.read_text('utf-8'))
            value.pop('detected_language', None)
            path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        await self.service.shutdown()
        self.service = VoiceService(self.tmp.name, transcriber)
        await self.service.start()
        self.assertIsNone(self.service.get('alice', voice['voice_id'])['detected_language'])
        self.assertEqual(self.service.resolve_reference('alice', voice['voice_id'], 1)['revision'], 1)
        self.assertIsNone(self.service.confirm('alice', voice['voice_id'], '수정 대사')['detected_language'])

    async def test_input_rejection_and_five_voice_limit(self):
        for args in (('alice', '', AUDIO), ('alice', 'x', b'playlist'), ('alice', 'x', b'')):
            with self.assertRaises(VoiceProfileError):
                await self.service.submit(*args)
        for _ in range(5):
            await self.create()
        with self.assertRaises(VoiceProfileError) as error:
            await self.service.submit('alice', 'sixth', AUDIO)
        self.assertEqual(error.exception.code, 'voice_limit')

    async def test_restart_marks_incomplete_processing_as_error(self):
        await self.service.shutdown()
        voice_id = 'a' * 32
        directory = Path(self.tmp.name) / owner_key('alice') / voice_id
        directory.mkdir(parents=True)
        (directory / 'upload.bin').write_bytes(AUDIO)
        (directory / 'transcript.json').write_text('{"private": "unfinished"}')
        self.service._write(directory / 'meta.json', dict(schema=1, voice_id=voice_id, status='processing'))
        self.service = VoiceService(self.tmp.name, transcriber)
        await self.service.start()
        self.assertEqual(self.service.get('alice', voice_id)['error'], 'processing_interrupted')
        self.assertFalse((directory / 'upload.bin').exists())
        self.assertFalse((directory / 'transcript.json').exists())

    async def test_processing_error_redacts_exception_and_removes_upload(self):
        def broken(directory):
            (Path(directory) / 'transcript.json').write_text('{broken')
            raise RuntimeError('private transcript and secret path')
        self.service.transcriber = broken
        voice = await self.create()
        self.assertEqual((voice['status'], voice['error']), ('error', 'audio_processing_failed'))
        self.assertNotIn('private', json.dumps(voice))
        self.assertFalse((Path(self.tmp.name) / owner_key('alice') / voice['voice_id'] / 'upload.bin').exists())
        self.assertFalse((Path(self.tmp.name) / owner_key('alice') / voice['voice_id'] / 'transcript.json').exists())

    async def test_one_active_four_waiting_single_user_and_shutdown(self):
        started, release = threading.Event(), threading.Event()
        calls = []
        def slow(directory):
            calls.append(str(directory))
            started.set()
            if not release.wait(5):
                raise RuntimeError('test timed out')
            return transcriber(directory)
        self.service.transcriber = slow
        active = await self.service.submit('alice', 'active', AUDIO)
        self.assertTrue(await asyncio.to_thread(started.wait, 2))
        try:
            with self.assertRaises(VoiceProfileError) as error:
                await self.service.submit('alice', 'second', AUDIO)
            self.assertEqual(error.exception.code, 'voice_processing')
            with self.assertRaises(VoiceProfileError):
                self.service.delete('alice', active['voice_id'])
            queued = [(user, await self.service.submit(user, 'queued', AUDIO)) for user in ('b', 'c', 'd', 'e')]
            with self.assertRaises(VoiceProfileError) as error:
                await self.service.submit('f', 'overflow', AUDIO)
            self.assertEqual(error.exception.status_code, 503)
            shutdown = asyncio.create_task(self.service.shutdown())
            await asyncio.sleep(.03)
            release.set()
            await shutdown
            self.assertEqual(len(calls), 1)
            for user, voice in queued:
                self.assertEqual(self.service.get(user, voice['voice_id'])['error'], 'processing_interrupted')
        finally:
            release.set()

    async def test_revision_validation_and_corruption_fail_closed(self):
        voice = await self.create()
        self.service.confirm('alice', voice['voice_id'], 'confirmed')
        for value in (True, 0, '1', '../1'):
            with self.assertRaises(VoiceProfileError):
                self.service.resolve_reference('alice', voice['voice_id'], value)
        with self.assertRaises(VoiceProfileError):
            self.service.select('alice', dict(voice_id=voice['voice_id'], revision=1, tts_model='cosyvoice'))
        item = Path(self.tmp.name) / owner_key('alice') / voice['voice_id'] / 'revisions/1.json'
        revision = json.loads(item.read_text())
        revision['audio_sha256'] = '0' * 64
        item.write_text(json.dumps(revision))
        with self.assertRaises(VoiceProfileError) as error:
            self.service.resolve_reference('alice', voice['voice_id'], 1)
        self.assertEqual(error.exception.code, 'voice_storage_error')

    async def test_cleanup_failure_does_not_kill_worker_or_block_next_job(self):
        original = Path.unlink
        failed = []
        def fail_once(path, *args, **kwargs):
            if path.name == 'upload.bin' and not failed:
                failed.append(True)
                raise PermissionError('private cleanup detail')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'unlink', fail_once):
            first = await self.create('alice')
            for _ in range(100):
                if self.service._active is None:
                    break
                await asyncio.sleep(.01)
            first = self.service.get('alice', first['voice_id'])
            self.assertEqual(first['error'], 'voice_storage_error')
            second = await self.create('bob')
        self.assertEqual(second['status'], 'review')
        self.assertFalse(self.service._worker.done())

    async def test_unexpected_job_error_releases_active_and_continues(self):
        original = self.service._process
        failed = []
        def fail_once(*args):
            if not failed:
                failed.append(True)
                raise OSError('private storage detail')
            return original(*args)
        with patch.object(self.service, '_process', fail_once):
            first = await self.create('alice')
            second = await self.create('bob')
        self.assertEqual(first['error'], 'audio_processing_failed')
        self.assertEqual(second['status'], 'review')
        self.assertFalse(self.service._worker.done())


if __name__ == '__main__':
    unittest.main()
