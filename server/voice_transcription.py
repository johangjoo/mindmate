"""Bounded local audio conversion and whisper.cpp transcription (no model imports)."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import shutil
import subprocess
import wave


MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MIN_SECONDS = 3.0
MAX_SECONDS = 30.0
MAX_TRANSCRIPTION_JSON_BYTES = 256 * 1024
LANGUAGE_CODE = re.compile(r'^[a-z]{2,3}$')


class TranscriptionError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def sniff_format(data):
    if len(data) >= 12 and data[:4] == b'RIFF' and data[8:12] == b'WAVE':
        return 'wav'
    if data[:4] == b'\x1a\x45\xdf\xa3':
        return 'matroska'
    if data[:3] == b'ID3' or (len(data) >= 2 and data[0] == 255 and data[1] & 224 == 224):
        return 'mp3'
    if len(data) >= 12 and data[4:8] == b'ftyp':
        return 'mov'
    raise TranscriptionError('unsupported_audio')


def inspect_reference(path):
    try:
        with wave.open(str(path), 'rb') as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getcomptype()) != (1, 2, 24000, 'NONE'):
                raise TranscriptionError('invalid_audio')
            count = audio.getnframes()
            duration = count / 24000
            if not MIN_SECONDS <= duration <= MAX_SECONDS:
                raise TranscriptionError('audio_duration')
            pcm = audio.readframes(count)
            if len(pcm) != count * 2:
                raise TranscriptionError('invalid_audio')
            samples = [sample[0] for sample in struct.iter_unpack('<h', pcm)]
            rms = math.sqrt(sum(sample * sample for sample in samples) / max(1, count)) / 32768
            if rms < 0.001:
                raise TranscriptionError('audio_silent')
    except (OSError, EOFError, wave.Error, struct.error):
        raise TranscriptionError('invalid_audio') from None
    return duration


def detected_language(path):
    """Read the detected language, not the CLI's requested ``auto`` language."""
    try:
        with Path(path).open('rb') as stream:
            raw = stream.read(MAX_TRANSCRIPTION_JSON_BYTES + 1)
        if len(raw) > MAX_TRANSCRIPTION_JSON_BYTES:
            raise ValueError()
        value = json.loads(raw)
        language = value['result']['language']
        if not isinstance(language, str) or not LANGUAGE_CODE.fullmatch(language):
            raise ValueError()
        return language
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, RecursionError):
        raise TranscriptionError('language_detection_failed') from None


class LocalTranscriber:
    def __init__(self, *, ffmpeg=None, whisper=None, model=None, runner=subprocess.run):
        project = Path(__file__).resolve().parents[1]
        self.ffmpeg = str(ffmpeg or os.getenv('MINDMATE_VOICE_FFMPEG') or shutil.which('ffmpeg') or '')
        self.whisper = str(whisper or os.getenv('MINDMATE_VOICE_WHISPER', str(project / 'tools/whisper.cpp/build/bin/Release/whisper-cli.exe')))
        self.model = str(model or os.getenv('MINDMATE_VOICE_WHISPER_MODEL', str(project / 'tools/whisper.cpp/ggml-small.bin')))
        self.runner = runner

    def _run(self, command, timeout):
        try:
            result = self.runner(command, shell=False, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 timeout=timeout, check=False,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except subprocess.TimeoutExpired:
            raise TranscriptionError('processing_timeout') from None
        except (OSError, ValueError):
            raise TranscriptionError('processor_unavailable') from None
        if result.returncode:
            raise TranscriptionError('audio_processing_failed')

    def __call__(self, directory):
        directory = Path(directory)
        source = directory / 'upload.bin'
        reference = directory / 'reference.wav'
        asr = directory / 'asr.wav'
        output = directory / 'transcript'
        try:
            with source.open('rb') as stream:
                fmt = sniff_format(stream.read(32))
            if not all(Path(value).is_file() for value in (self.ffmpeg, self.whisper, self.model)):
                raise TranscriptionError('processor_unavailable')
            common = [self.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error',
                      '-protocol_whitelist', 'file,pipe', '-f', fmt]
            if fmt == 'mov':
                common += ['-enable_drefs', '0', '-use_absolute_path', '0']
            self._run(common + ['-i', str(source), '-map', '0:a:0', '-vn', '-sn', '-dn',
                                '-map_metadata', '-1', '-t', '31', '-ac', '1', '-ar', '24000',
                                '-c:a', 'pcm_s16le', '-threads', '1', '-y', str(reference)], 60)
            duration = inspect_reference(reference)
            self._run([self.ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error',
                       '-protocol_whitelist', 'file,pipe', '-f', 'wav', '-i', str(reference),
                       '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', '-threads', '1',
                       '-y', str(asr)], 30)
            # Do not enable translation: reference text must match the source audio.
            self._run([self.whisper, '-m', self.model, '-f', str(asr), '-l', 'auto', '-ng',
                       '-t', '4', '-nt', '-otxt', '-oj', '-of', str(output), '-np'], 300)
            try:
                transcript = output.with_suffix('.txt').read_text('utf-8').strip()
            except (OSError, UnicodeError):
                raise TranscriptionError('transcription_failed') from None
            if not transcript or len(transcript) > 2000:
                raise TranscriptionError('empty_transcript' if not transcript else 'transcript_too_long')
            language = detected_language(output.with_suffix('.json'))
            return {'transcript': transcript, 'detected_language': language, 'duration_s': round(duration, 3),
                    'audio_sha256': hashlib.sha256(reference.read_bytes()).hexdigest()}
        finally:
            for temporary in (source, asr, output.with_suffix('.txt'), output.with_suffix('.json')):
                temporary.unlink(missing_ok=True)
