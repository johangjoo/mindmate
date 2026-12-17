"""Synthetic ASR-only tests. No recognizer model, microphone or API is used."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from pathlib import Path
import sys
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unicodedata
import unittest
from unittest.mock import Mock, patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wakeword.phrases import compact_phrase, fetch_wake_profile, robot_wake_phrases
from wakeword.factory import create_wakeword_detector
from wakeword.sherpa_detector import SherpaWakeWordDetector, _overlap_score, _write_hint_vocab


LEGACY = ("마인드메이트야", "마인드메이트", "마인드매이트야")
TEST_ALIASES = ("별비차", "별빛이", "별삐차")


class ProfileSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = SimpleNamespace(memory_server_url="https://unused.invalid/api/",
                                      memory_user_id="u+test", memory_api_key="mock-key")
        self.payload = dict(user_id="u+test", robot_name="포포", aliases=["뽀포야"], status="ready")
        self.requests = []

    async def fetch(self, *responses):
        queue = iter(responses)

        def respond(request):
            self.requests.append(request)
            self.assertEqual(request.headers["X-API-Key"], "mock-key")
            self.assertEqual(request.content, b"")
            return next(queue)

        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with patch("httpx.AsyncClient", return_value=client) as factory:
            result = await fetch_wake_profile(self.config)
            factory.assert_called_once_with(timeout=5, follow_redirects=False, trust_env=False)
            return result

    async def test_sync_empty_post_returns_one_authenticated_snapshot(self):
        result = await self.fetch(httpx.Response(200, json=self.payload))
        self.assertEqual(result, ("포포", ("뽀포야",)))
        self.assertEqual(self.requests[0].method, "POST")
        self.assertEqual(self.requests[0].url.raw_path, b"/api/users/u%2Btest/wake-phrases/sync")

    async def test_pending_or_unavailable_uses_current_name_immediately(self):
        for status in ("pending", "unavailable", "unsupported"):
            data = dict(self.payload, status=status, aliases=[])
            if status == "unsupported":
                data["robot_name"] = None
            result = await self.fetch(httpx.Response(200, json=data))
            self.assertEqual(result, (data["robot_name"], ()))

    async def test_only_missing_route_falls_back_to_legacy_profile(self):
        for code in (404, 405):
            value = await self.fetch(httpx.Response(code), httpx.Response(200, json=self.payload))
            self.assertEqual(value, ("포포", ()))
            self.assertEqual(self.requests[-1].method, "GET")
            self.assertEqual(self.requests[-1].url.raw_path, b"/api/users/u%2Btest/profile")
        for code in (307, 401, 429, 500):
            with self.assertRaises(httpx.HTTPStatusError):
                await self.fetch(httpx.Response(code))

    async def test_wrong_account_and_untrusted_aliases_are_rejected(self):
        for changes in (dict(user_id="other"), dict(robot_name=7), dict(status="unknown"),
                        dict(status="pending"), dict(aliases="뽀포야"), dict(aliases=["뽀포야"] * 9),
                        dict(aliases=["가"]), dict(aliases=["형/주야"]), dict(aliases=["가" * 14]),
                        dict(aliases=[None]), dict(aliases=["뽀 포야"])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                await self.fetch(httpx.Response(200, json=dict(self.payload, **changes)))
        with self.assertRaises(ValueError):
            await self.fetch(httpx.Response(404), httpx.Response(200, json=dict(self.payload, user_id="other")))


class PhraseTests(unittest.TestCase):
    def test_vocative_is_first_with_original_spacing(self):
        self.assertEqual(robot_wake_phrases("하늘", LEGACY), ("하늘아", "하늘"))
        self.assertEqual(robot_wake_phrases("하루", LEGACY), ("하루야", "하루"))
        self.assertEqual(robot_wake_phrases("  소중 한 별  ", LEGACY), ("소중 한 별아", "소중 한 별"))

    def test_hangul_normalization_and_space_categories(self):
        self.assertEqual(robot_wake_phrases(unicodedata.normalize("NFD", "하늘"), LEGACY), ("하늘아", "하늘"))
        self.assertEqual(robot_wake_phrases("하\u00a0늘", LEGACY), ("하\u00a0늘아", "하\u00a0늘"))
        self.assertEqual(robot_wake_phrases("마인드  메이트", LEGACY)[0], "마인드  메이트야")

    def test_only_default_name_inherits_local_aliases(self):
        for name in ("마인드메이트", "마인드 메이트"):
            with self.subTest(name=name):
                phrases = robot_wake_phrases(name, LEGACY)
                self.assertTrue(set(LEGACY).issubset({compact_phrase(s) for s in phrases}))
                self.assertEqual(len(phrases), len({compact_phrase(s) for s in phrases}))
        self.assertEqual(robot_wake_phrases("별빛", LEGACY), ("별빛아", "별빛"))
        self.assertEqual(robot_wake_phrases("마인드 메이트", LEGACY)[:2], ("마인드 메이트야", "마인드 메이트"))

    def test_new_supported_name_does_not_keep_unrelated_aliases(self):
        self.assertEqual(robot_wake_phrases("다정이", LEGACY), ("다정이야", "다정이"))

    def test_generated_aliases_are_limited_and_deduplicated_after_primary_phrases(self):
        self.assertEqual(robot_wake_phrases("포 포", LEGACY, ("포포야", "포포", "뽀포야", "뽀포야")),
                         ("포 포야", "포 포", "뽀포야"))
        self.assertEqual(robot_wake_phrases("별빛", LEGACY, ("별비차", "별비기")),
                         ("별빛아", "별빛", "별비차", "별비기"))
        self.assertEqual(robot_wake_phrases("하루", LEGACY, ("하루야/별빛아",)), ("하루야", "하루"))
        self.assertEqual(robot_wake_phrases(None, LEGACY, ("뽀포야",)), robot_wake_phrases(None, LEGACY))

    def test_invalid_name_has_stable_legacy_fallback(self):
        expected = LEGACY
        for name in (None, 1, True, {}, [], "", " ", "별", "하" * 13, "하늘2", "MindMate",
                     "하늘!", "하\n늘", "하\t늘", "하\u200b늘", "하늘\x00", "🙂하늘", "ㄴㅏㄴㅏ"):
            with self.subTest(name=repr(name)):
                self.assertEqual(robot_wake_phrases(name, LEGACY), expected)

    def test_syllable_limit_counts_letters_not_spaces(self):
        valid = " ".join("가" * 12)
        self.assertEqual(robot_wake_phrases(valid, LEGACY)[0], valid + "야")
        self.assertEqual(robot_wake_phrases("가" * 13, LEGACY)[0], "마인드메이트야")
        self.assertEqual(robot_wake_phrases("하" + " " * 80 + "늘", LEGACY)[0], "마인드메이트야")
        wide = "하" + " " * 78 + "늘"
        self.assertEqual(robot_wake_phrases(wide, LEGACY)[0], wide + "아")
        SherpaWakeWordDetector._validate_phrases(robot_wake_phrases(wide, LEGACY))

    def test_bad_fallback_entries_cannot_remove_the_safe_default(self):
        self.assertEqual(robot_wake_phrases(None, ()), ("마인드메이트야",))
        self.assertEqual(robot_wake_phrases(None, None), ("마인드메이트야",))
        self.assertEqual(robot_wake_phrases(None, ("마인드 메이트야", "마인드메이트야", None, "", "\x00", "하늘")),
                         ("마인드메이트야", "하늘"))
        many = tuple("alias" + str(i) for i in range(100))
        for name in (None, "마인드 메이트"):
            phrases = robot_wake_phrases(name, many)
            self.assertEqual(len(phrases), 64)
            SherpaWakeWordDetector._validate_phrases(phrases)

    def test_asr_comparison_ignores_all_whitespace_and_normalizes_hangul(self):
        for text in ("마인드메이트야", "마 인 드\t메 이 트 야", "마인드\n메이트야",
                     unicodedata.normalize("NFD", "마인드메이트야")):
            self.assertEqual(_overlap_score(text, "마인드 메이트야"), 1.0)
        self.assertEqual(_overlap_score("안녕 별 비 차", "별비차"), 1.0)
        self.assertLess(_overlap_score("별빛", "별빛아"), 1.0)
        self.assertEqual(_overlap_score(" \t", "별빛"), 0)
        self.assertEqual(_overlap_score("별빛", " \n"), 0)


class ProductWakeTests(unittest.TestCase):
    def setUp(self):
        self.rec = Mock()
        self.enterContext(patch.object(SherpaWakeWordDetector, "_resolve_model_dir", return_value=Path("unused")))
        self.enterContext(patch.object(SherpaWakeWordDetector, "_build_recognizer", return_value=self.rec))
        self.config = SimpleNamespace(profile=SimpleNamespace(
            wake_engine="sherpa", wake_phrases=robot_wake_phrases("별빛", LEGACY, TEST_ALIASES),
            input_device="default", wake_model_path=None, wake_sensitivity=1.0, wake_debounce_seconds=.8))
        self.product = create_wakeword_detector(self.config, prefer_name=True)
        self.product._can_bias = True

    def test_full_call_does_not_wait_for_endpoint_but_bare_name_does(self):
        self.assertEqual(self.product._debounce, 0)
        self.assertEqual(self.product._detect("저기, 별 빛 아"), "별빛아")
        self.assertEqual(self.product._detect("별 비 차?"), "별비차")
        self.assertEqual(self.product._detect("별삐차"), "별삐차")
        self.assertIsNone(self.product._detect("별빛"))
        self.assertIsNone(self.product._detect("별빛기 시대", endpoint=True))
        self.assertEqual(self.product._detect("별빛.", endpoint=True), "별빛")
        self.assertIsNone(self.product._detect("진짜인가"))

    def test_alias_must_not_trigger_mid_word_in_a_non_call(self):
        self.product.set_wake_phrases(robot_wake_phrases("별빛", LEGACY, (*TEST_ALIASES, "별비기")))
        for word in ("별비기", "별빛이"):
            self.assertIsNone(self.product._detect(word))
            self.assertIsNone(self.product._detect(word + " 시"))
            self.assertIsNone(self.product._detect(word + " 시대", endpoint=True))
            self.assertEqual(self.product._detect(word + "!", endpoint=True), word)
        self.assertEqual(self.product._detect("별비차 안녕"), "별비차")

    def test_hotwords_follow_name_and_do_not_persist_after_switch(self):
        self.product._new_stream(self.product._phrase_snapshot()[1])
        self.rec.create_stream.assert_called_once_with(hotwords="별빛아")
        self.product.set_wake_phrases(("하늘아","하늘"))
        self.product._new_stream(self.product._phrase_snapshot()[1])
        self.rec.create_stream.assert_called_with(hotwords="하늘아")
        self.assertIsNone(self.product._detect("별빛아"))
        self.assertEqual(self.product._detect("하늘아"),"하늘아")

    def test_generated_aliases_match_without_all_becoming_hotwords(self):
        phrases = robot_wake_phrases("포 포", LEGACY, ("뽀포야", "뽀포"))
        self.product.set_wake_phrases(phrases)
        self.product._new_stream(phrases)
        self.rec.create_stream.assert_called_once_with(hotwords="포포야")
        self.assertIsNone(self.product._detect("포포"))
        self.assertIsNone(self.product._detect("뽀포"))
        self.assertIsNone(self.product._detect("포포를 불러", endpoint=True))
        self.assertEqual(self.product._detect("포 포!", endpoint=True), "포 포")
        self.assertEqual(self.product._detect("뽀포!", endpoint=True), "뽀포")
        self.assertEqual(self.product._detect("뽀 포 야"), "뽀포야")

    def test_one_bad_hotword_does_not_disable_future_names(self):
        self.rec.create_stream.side_effect = [RuntimeError(), object(), object()]
        self.product._new_stream(("하늘아",))
        self.rec.create_stream.assert_called_with()
        self.product._new_stream(("포포야",))
        self.rec.create_stream.assert_called_with(hotwords="포포야")

    def test_unsupported_hotword_falls_back(self):
        plain = object()
        self.rec.create_stream.side_effect = [TypeError(), plain]
        self.assertIs(self.product._new_stream(("별빛아",)), plain)
        self.assertFalse(self.product._can_bias)

    def test_other_clients_keep_default_delay_and_original_matching(self):
        detector = create_wakeword_detector(self.config)
        self.assertEqual(detector._debounce, .8)
        self.assertEqual(detector._detect("별빛"), "별빛")
        detector._new_stream(self.config.profile.wake_phrases)
        self.rec.create_stream.assert_called_once_with()

    def test_hint_vocab_uses_model_piece_order_without_modifying_assets(self):
        with TemporaryDirectory() as folder:
            token_file = Path(folder)/"tokens.txt"
            data = "<blk> 0\n<sos/eos> 1\n<unk> 2\n▁별 3\n빛 4\n아 5\n"
            token_file.write_text(data, encoding="utf-8")
            vocab = Path(folder)/"output.vocab"
            _write_hint_vocab(token_file, vocab)
            entries = [line.split() for line in vocab.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([x[0] for x in entries], ["▁별","빛","아"])
            self.assertGreater(float(entries[0][1]), float(entries[-1][1]))
            self.assertEqual(data, token_file.read_text(encoding="utf-8"))


class FakeStream:
    def __init__(self, recognizer):
        self.recognizer = recognizer
        self.text = ""

    def accept_waveform(self, rate, samples):
        self.text = samples
        self.recognizer.accepted.append(samples)


class FakeRecognizer:
    def __init__(self):
        self.created = 0
        self.accepted = []
        self.hints = []

    def create_stream(self, *, hotwords=None):
        self.created += 1
        self.hints.append(hotwords)
        return FakeStream(self)

    def is_ready(self, stream):
        return False

    def get_result(self, stream):
        return stream.text

    def is_endpoint(self, stream):
        return False


async def eventually(predicate):
    for _ in range(1000):
        if predicate():
            return
        await asyncio.sleep(.001)
    raise AssertionError("Synthetic ASR state did not change")


class DynamicDetectorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.recognizer = FakeRecognizer()
        self.model = self.enterContext(patch.object(SherpaWakeWordDetector, "_build_recognizer", return_value=self.recognizer))
        self.enterContext(patch.object(SherpaWakeWordDetector, "_resolve_model_dir", return_value=Path("unused-model")))
        self.audio = self.enterContext(patch("wakeword.sherpa_detector.sd.InputStream", return_value=nullcontext()))
        self.enterContext(patch("builtins.print"))
        self.callback = Mock()
        self.detector = SherpaWakeWordDetector(("별빛아",), None, debounce_seconds=0, on_recognition=self.callback)
        self.tasks = []

    async def asyncTearDown(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def listening(self):
        task = asyncio.create_task(self.detector.wait_for_wake_phrase())
        self.tasks.append(task)
        await eventually(lambda: self.audio.call_count > 0)
        return task

    def test_setter_reuses_the_model_and_is_idempotent(self):
        self.assertFalse(self.detector.set_wake_phrases(("별빛아",)))
        self.assertEqual(self.detector._phrase_snapshot()[0], 0)
        self.assertTrue(self.detector.set_wake_phrases(("하늘아", "하늘")))
        self.assertEqual(self.detector._phrase_snapshot(), (1, ("하늘아", "하늘")))
        self.model.assert_called_once()
        self.audio.assert_not_called()
        self.assertIsNone(self.detector._detect("별빛아"))
        self.assertEqual(self.detector._detect("하 늘 아"), "하늘아")

    def test_invalid_setter_preserves_current_phrases(self):
        for invalid in ((), [], "하늘아", (None,), ("",), ("  ",), ("가" * 82,), ("가",) * 65):
            with self.subTest(value=repr(invalid)):
                with self.assertRaises(ValueError):
                    self.detector.set_wake_phrases(invalid)
                self.assertEqual(self.detector._phrase_snapshot(), (0, ("별빛아",)))

    async def test_legacy_alias_match_still_returns_the_configured_phrase(self):
        self.detector.set_wake_phrases(TEST_ALIASES)
        task = await self.listening()
        self.detector._queue.put("저기 별 비 차")
        self.assertEqual(await asyncio.wait_for(task, 1), "별비차")
        self.callback.assert_called_once_with("detect", "별비차")

    async def test_pending_queue_read_is_discarded_on_name_change(self):
        self.detector._can_bias = True
        self.detector._prefer_name = True
        task = await self.listening()
        self.detector.set_wake_phrases(("하늘아", "하늘"))
        self.detector._queue.put("하늘아")
        await eventually(lambda: self.recognizer.created == 2)
        self.assertEqual(self.recognizer.hints, ["별빛아", "하늘아"])
        self.assertFalse(task.done())
        self.assertEqual(self.recognizer.accepted, [])
        self.detector._queue.put("하 늘 아")
        self.assertEqual(await asyncio.wait_for(task, 1), "하늘아")
        self.model.assert_called_once()
        self.audio.assert_called_once()

    async def test_debounced_old_match_and_queued_old_audio_cannot_start_a_session(self):
        self.detector._debounce = .03
        task = await self.listening()
        self.detector._queue.put("별빛아")
        await eventually(lambda: self.recognizer.accepted == ["별빛아"])
        self.detector.set_wake_phrases(("하루야", "하루"))
        self.detector._queue.put("별빛아")
        await eventually(lambda: self.recognizer.created == 2)
        self.assertTrue(self.detector._queue.empty())
        self.assertFalse(task.done())
        self.callback.assert_not_called()
        self.detector._queue.put("하 루 야")
        self.assertEqual(await asyncio.wait_for(task, 1), "하루야")
        self.callback.assert_called_once_with("detect", "하루야")
        self.audio.assert_called_once()
        self.model.assert_called_once()

    async def test_same_phrases_do_not_cancel_a_valid_debounced_match(self):
        self.detector._debounce = .02
        task = await self.listening()
        self.detector._queue.put("별빛아")
        await eventually(lambda: bool(self.recognizer.accepted))
        self.assertFalse(self.detector.set_wake_phrases(("별빛아",)))
        self.assertEqual(await asyncio.wait_for(task, 1), "별빛아")
        self.assertEqual(self.recognizer.created, 1)

    async def test_cancel_during_update_releases_the_pending_queue_read(self):
        task = await self.listening()
        self.detector.set_wake_phrases(("하늘아",))
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.assertTrue(task.cancelled())
        self.callback.assert_not_called()


if __name__ == "__main__":
    unittest.main()
