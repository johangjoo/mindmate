import unittest

from pc_test_app.photo_round import PhotoRound


def frame(at):
    return dict(captured_at=at, timestamp=1700000000+at, jpeg='unused')


class PhotoRoundTests(unittest.TestCase):
    def test_single_frame_is_fresh_and_immediately_complete(self):
        r = PhotoRound(100, 1, single=True)
        self.assertTrue(r.update([frame(99), frame(100)], 100))
        self.assertEqual(len(r.frames), 0)
        self.assertTrue(r.update([frame(100.1)], 100.1))
        self.assertEqual(r.snapshot()['offsets_s'], [0])
        self.assertEqual(r.snapshot()['seconds'], 0)
        self.assertFalse(r.update([frame(103)], 103))

    def test_counts_actual_frames_not_time_or_old_buffer(self):
        r = PhotoRound(100, 1)
        self.assertTrue(r.update([frame(t) for t in (90, 95, 100)], 100))
        self.assertEqual(r.snapshot()['count'], 0)
        self.assertTrue(r.update([], 110))
        self.assertEqual(r.snapshot()['count'], 0)
        frames = []
        for at, count in [(110.1, 1), (112, 1), (115.1, 2), (117, 2), (120.1, 3)]:
            frames.append(frame(at))
            self.assertTrue(r.update(frames, at))
            self.assertEqual(r.snapshot()['count'], count)
        self.assertEqual(r.snapshot()['offsets_s'], [0, 5, 10])
        self.assertNotIn('jpeg', str(r.snapshot()))

    def test_missing_or_stale_slots_require_new_round(self):
        r = PhotoRound(100, 1)
        self.assertTrue(r.update([frame(100.1)], 100.1))
        self.assertFalse(r.update([frame(106)], 106))
        self.assertEqual(len(r.frames), 1)
        r = PhotoRound(200, 2)
        self.assertTrue(r.update([frame(t) for t in (200.1, 205.1, 210.1)], 210.1))
        self.assertFalse(r.update([frame(213)], 213))

    def test_only_real_nearby_distinct_frames_and_no_future_frames(self):
        r = PhotoRound(10, 1)
        self.assertTrue(r.update([frame(t) for t in (10.1, 15.2, 20.3)], 10.1))
        self.assertEqual(len(r.frames), 1)
        self.assertTrue(r.update([frame(t) for t in (10.1, 15.2, 20.3)], 20.3))
        self.assertEqual(r.snapshot()['offsets_s'], [0, 5.1, 10.2])


if __name__ == '__main__':
    unittest.main()
