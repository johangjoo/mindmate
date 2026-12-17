import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
import wave

from server.voice_transcription import (LocalTranscriber, TranscriptionError, inspect_reference, sniff_format,
                                       detected_language, MAX_TRANSCRIPTION_JSON_BYTES)


def wav(path, seconds=3, sample=b'\xe8\x03', channels=1, rate=24000):
    with wave.open(str(path), 'wb') as stream:
        stream.setparams((channels, 2, rate, 0, 'NONE', 'not compressed'))
        stream.writeframes(sample * int(seconds * rate) * channels)


class TranscriptionTests(unittest.TestCase):
    def test_sniff_allowlist_rejects_playlist_and_mismatched_extension(self):
        for data, fmt in ((b'RIFF0000WAVE', 'wav'), (b'\x1aE\xdf\xa3', 'matroska'),
                          (b'ID3abc', 'mp3'), (b'\xff\xfbabc', 'mp3'), (b'0000ftypM4A ', 'mov')):
            self.assertEqual(sniff_format(data), fmt)
        for data in (b'#EXTM3U\nfile:/secret', b'http://host/audio.wav', b'', b'<html>', b'RIFF0000evil'):
            with self.assertRaises(TranscriptionError):
                sniff_format(data)

    def test_duration_silence_and_pcm_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'test.wav'
            for seconds in (3, 30):
                wav(path, seconds)
                self.assertEqual(inspect_reference(path), seconds)
            for kwargs, code in (({'seconds': 2.99}, 'audio_duration'), ({'seconds': 30.01}, 'audio_duration'),
                                 ({'sample': b'\x00\x00'}, 'audio_silent'), ({'channels': 2}, 'invalid_audio')):
                wav(path, **kwargs)
                with self.assertRaises(TranscriptionError) as error:
                    inspect_reference(path)
                self.assertEqual(error.exception.code, code)

    def test_fixed_demux_cpu_whisper_cleanup_and_no_output_logging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('ffmpeg.exe', 'whisper.exe', 'model.bin'):
                (root / name).write_bytes(b'exists')
            calls = []
            def run(args, **kwargs):
                calls.append((args, kwargs))
                if args[0].endswith('ffmpeg.exe'):
                    wav(Path(args[-1]), rate=16000 if args[-1].endswith('asr.wav') else 24000)
                else:
                    output = Path(args[args.index('-of') + 1])
                    output.with_suffix('.txt').write_text('  今日はいい天気ですね。\n', encoding='utf-8')
                    output.with_suffix('.json').write_text(json.dumps({
                        'params': {'language': 'auto', 'translate': False},
                        'result': {'language': 'ja'},
                    }), encoding='utf-8')
                return SimpleNamespace(returncode=0)
            processor = LocalTranscriber(ffmpeg=root/'ffmpeg.exe', whisper=root/'whisper.exe', model=root/'model.bin', runner=run)
            (root/'upload.bin').write_bytes(b'0000ftypM4A ')
            result = processor(root)
            self.assertEqual(result['transcript'], '今日はいい天気ですね。')
            self.assertEqual(result['detected_language'], 'ja')
            self.assertEqual(result['audio_sha256'], hashlib.sha256((root/'reference.wav').read_bytes()).hexdigest())
            self.assertIn('-ng', calls[-1][0])
            self.assertEqual(calls[-1][0][calls[-1][0].index('-l') + 1], 'auto')
            self.assertIn('-oj', calls[-1][0])
            self.assertNotIn('-tr', calls[-1][0])
            self.assertNotIn('--translate', calls[-1][0])
            self.assertEqual(calls[-1][0][calls[-1][0].index('-t') + 1], '4')
            self.assertEqual(calls[0][0][calls[0][0].index('-f') + 1], 'mov')
            self.assertEqual(calls[0][0][calls[0][0].index('-enable_drefs') + 1], '0')
            self.assertEqual(calls[0][0][calls[0][0].index('-t') + 1], '31')
            for _, kwargs in calls:
                self.assertFalse(kwargs['shell'])
                self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
                self.assertEqual(kwargs['stdout'], subprocess.DEVNULL)
                self.assertGreater(kwargs['timeout'], 0)
            for name in ('upload.bin', 'asr.wav', 'transcript.txt', 'transcript.json'):
                self.assertFalse((root/name).exists())

    def test_detected_language_requires_bounded_valid_result_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'transcript.json'
            for language in ('ko', 'ja', 'en', 'haw'):
                path.write_text(json.dumps({'params': {'language': 'auto'}, 'result': {'language': language}}))
                self.assertEqual(detected_language(path), language)
            for value in ({}, {'params': {'language': 'ko'}}, [], {'result': []},
                          {'result': {'language': 'auto'}}, {'result': {'language': 'Japanese'}},
                          {'result': {'language': None}}, {'result': {'language': 1}},
                          {'result': {'language': 'ja\n'}}):
                with self.subTest(value=value):
                    path.write_text(json.dumps(value))
                    with self.assertRaises(TranscriptionError) as error:
                        detected_language(path)
                    self.assertEqual(error.exception.code, 'language_detection_failed')
            for raw in (b'{broken', b'\xff', b' ' * (MAX_TRANSCRIPTION_JSON_BYTES + 1)):
                path.write_bytes(raw)
                with self.assertRaises(TranscriptionError):
                    detected_language(path)
            path.unlink()
            with self.assertRaises(TranscriptionError):
                detected_language(path)

    def test_bad_language_metadata_fails_without_retaining_transcription_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            executable = root / 'processor'
            executable.write_bytes(b'x')
            def broken_metadata(args, **kwargs):
                if '-of' in args:
                    output = Path(args[args.index('-of') + 1])
                    output.with_suffix('.txt').write_text('日本語の原文です。', encoding='utf-8')
                    output.with_suffix('.json').write_text('{broken', encoding='utf-8')
                else:
                    wav(Path(args[-1]))
                return SimpleNamespace(returncode=0)
            processor = LocalTranscriber(ffmpeg=executable, whisper=executable, model=executable, runner=broken_metadata)
            (root/'upload.bin').write_bytes(b'ID3')
            with self.assertRaises(TranscriptionError) as error:
                processor(root)
            self.assertEqual(error.exception.code, 'language_detection_failed')
            self.assertTrue((root/'reference.wav').is_file())
            for name in ('upload.bin', 'asr.wav', 'transcript.txt', 'transcript.json'):
                self.assertFalse((root/name).exists())

    def test_timeout_redaction_and_empty_transcript(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            executable = root/'processor'
            executable.write_bytes(b'x')
            def timeout(args, **kwargs):
                raise subprocess.TimeoutExpired(args, 1, output='private transcript')
            processor = LocalTranscriber(ffmpeg=executable, whisper=executable, model=executable, runner=timeout)
            (root/'upload.bin').write_bytes(b'ID3')
            with self.assertRaises(TranscriptionError) as error:
                processor(root)
            self.assertEqual(str(error.exception), 'processing_timeout')
            self.assertFalse((root/'upload.bin').exists())
            def empty(args, **kwargs):
                if '-of' in args:
                    Path(args[args.index('-of')+1]+'.txt').write_text('  ')
                else:
                    wav(Path(args[-1]))
                return SimpleNamespace(returncode=0)
            processor.runner = empty
            (root/'upload.bin').write_bytes(b'ID3')
            with self.assertRaises(TranscriptionError) as error:
                processor(root)
            self.assertEqual(error.exception.code, 'empty_transcript')


if __name__ == '__main__':
    unittest.main()
