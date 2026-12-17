import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tts_experiments/cosyvoice3"))
from reference_voice import load_reference, ReferenceVoiceError, validate_reference


class ReferenceVoiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.reference = dict(owner_key="a" * 64, voice_id="b" * 32, revision=1)
        self.folder = self.root / self.reference["owner_key"] / self.reference["voice_id"]
        (self.folder / "revisions").mkdir(parents=True)
        self.write_audio()
        self.meta = dict(schema=1, status="ready", revision=1)
        self.revision = dict(schema=1, status="ready", revision=1, transcript="synthetic fixture transcript",
                             audio_sha256=hashlib.sha256((self.folder / "reference.wav").read_bytes()).hexdigest())
        self.write_json()

    def write_audio(self, rate=24000, seconds=3, channels=1):
        with wave.open(str(self.folder / "reference.wav"), "wb") as stream:
            stream.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
            stream.writeframes(b"\x01\x00" * rate * seconds * channels)

    def write_json(self):
        (self.folder / "meta.json").write_text(json.dumps(self.meta), encoding="utf-8")
        (self.folder / "revisions/1.json").write_text(json.dumps(self.revision), encoding="utf-8")

    def load(self, value=None):
        return load_reference(self.reference if value is None else value, root=self.root)

    def test_ready_and_older_immutable_revision_remain_available(self):
        value = self.load()
        self.assertEqual(value.prompt_text, self.revision["transcript"])
        self.assertEqual(value.prompt_audio, self.folder / "reference.wav")
        self.meta["revision"] = 2
        self.write_json()
        self.assertEqual(self.load(), value)
        self.assertNotEqual(value.cache_key("qwen-0.6b"), value.cache_key("qwen-1.7b"))
        with self.assertRaises(ReferenceVoiceError) as caught:
            self.load(dict(self.reference, revision=3))
        self.assertEqual(caught.exception.status, 404)

    def test_validation_rejects_path_inputs_bool_revisions_and_extra_fields(self):
        for changes in (dict(owner_key="../other"), dict(voice_id="x" * 32), dict(revision=True),
                        dict(revision=-1), dict(revision=2**40), dict(path="reference.wav")):
            with self.assertRaises(ReferenceVoiceError):
                validate_reference(dict(self.reference, **changes))

    def test_wrong_owner_missing_deleted_and_unready_never_fall_back(self):
        for value in (dict(self.reference, owner_key="c" * 64), dict(self.reference, voice_id="c" * 32)):
            with self.assertRaises(ReferenceVoiceError) as caught:
                self.load(value)
            self.assertEqual(caught.exception.status, 404)
        for status, expected in (("deleted", 404), ("draft", 422), ("transcribing", 422)):
            self.meta["status"] = status
            self.write_json()
            with self.assertRaises(ReferenceVoiceError) as caught:
                self.load()
            self.assertEqual(caught.exception.status, expected)

    def test_audio_hash_and_real_wave_format_are_checked(self):
        self.write_audio(rate=16000)
        with self.assertRaisesRegex(ReferenceVoiceError, "voice_audio_hash_mismatch"):
            self.load()
        for kwargs in (dict(rate=16000), dict(seconds=2), dict(channels=2)):
            self.write_audio(**kwargs)
            self.revision["audio_sha256"] = hashlib.sha256((self.folder / "reference.wav").read_bytes()).hexdigest()
            self.write_json()
            with self.assertRaisesRegex(ReferenceVoiceError, "invalid_voice_audio"):
                self.load()

    def test_malformed_revision_or_transcript_is_rejected(self):
        original = dict(self.revision)
        for change in (dict(revision=True), dict(revision=2), dict(status="draft"),
                       dict(transcript=" "), dict(transcript="x" * 2001), dict(audio_sha256="bad")):
            self.revision = dict(original, **change)
            self.write_json()
            with self.assertRaises(ReferenceVoiceError):
                self.load()
        (self.folder / "meta.json").write_bytes(b"x" * 20000)
        with self.assertRaises(ReferenceVoiceError):
            self.load()

    def test_symlink_is_rejected_even_when_target_is_inside_store(self):
        path = self.folder / "reference.wav"
        actual = self.folder / "actual.wav"
        path.rename(actual)
        try:
            path.symlink_to(actual)
        except OSError:
            self.skipTest("Host does not permit fixture symlinks")
        with self.assertRaisesRegex(ReferenceVoiceError, "invalid_voice_storage"):
            self.load()
