"""Exercise presence freshness without a camera or heavy model dependencies."""
import threading
import unittest
from unittest.mock import Mock

from gesture.scene_presence import ScenePresence


class PresenceTests(unittest.TestCase):
    def setUp(self):
        self.detector = Mock()
        self.detector.count.return_value = 1
        self.check = ScenePresence(lambda: self.detector)
        self.addCleanup(self.check.close)

    def observe(self, at, data=b'frame', std=30, mean=128):
        image, gray = Mock(), Mock()
        image.tobytes.return_value = data
        gray.std.return_value = std
        gray.mean.return_value = mean
        return self.check.observe(image, gray, at)

    def test_slow_job_is_never_relabelled_with_a_new_timestamp_or_queued(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.detector.count.side_effect = lambda _: 1 if release.wait(5) else 0
        self.assertFalse(self.observe(10)['ok'])
        first = self.check._pending
        self.assertFalse(self.observe(12.5)['ok'])
        self.assertIs(self.check._pending, first)
        release.set()
        first.result(2)
        self.assertEqual(self.observe(12.6), dict(people=1, ok=True, at=10))

    def test_black_blank_and_frozen_images_cannot_use_an_old_person(self):
        self.observe(1)
        self.check._pending.result(2)
        self.assertTrue(self.observe(1.2)['ok'])
        self.assertFalse(self.observe(4)['ok'])
        self.assertFalse(self.observe(4.1, b'dark', std=4, mean=1)['ok'])
        self.assertFalse(self.observe(4.2, b'blank', std=0)['ok'])
        self.assertFalse(self.observe(4.3, b'recovered')['ok'])
        self.check._pending.result(2)
        self.assertEqual(self.observe(4.4, b'next')['at'], 4.3)

    def test_blank_supersedes_a_pending_positive_and_detector_errors_are_closed(self):
        self.observe(2)
        self.check._pending.result(2)
        self.assertFalse(self.observe(2.2, std=0)['ok'])
        self.detector.count.side_effect = ValueError('not ready')
        self.assertFalse(self.observe(3)['ok'])
        self.assertIsInstance(self.check._pending.exception(2), ValueError)
        self.assertFalse(self.observe(3.2)['ok'])
