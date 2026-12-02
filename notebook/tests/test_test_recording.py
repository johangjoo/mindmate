import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pc_test_app.scene_analysis import SceneAnalysis
from pc_test_app.test_recording import TestRecorder


class TestRecordingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / 'records'
        self.recorder = TestRecorder(self.directory)

    def rows(self):
        return [json.loads(line) for line in self.recorder.path.read_text(encoding='utf-8').splitlines()]

    def test_lazy_creation_utf8_newlines_and_distinct_sessions(self):
        self.assertFalse(self.directory.exists())
        self.assertIsNone(self.recorder.snapshot()['path'])
        observation = '  휴대폰을 봅니다.\n第二行\n'
        for event in ('start', 'result', 'review'):
            self.assertTrue(self.recorder.append(event, dict(run_id='same', text=observation)))
        rows = self.rows()
        self.assertEqual([r['event'] for r in rows], ['start', 'result', 'review'])
        self.assertTrue(all(r['text'] == observation for r in rows))
        self.assertEqual(len({r['event_id'] for r in rows}), 3)
        self.assertEqual(self.recorder.count, 1)
        second = TestRecorder(self.directory)
        second.append('start', dict(run_id='other'))
        self.assertNotEqual(self.recorder.path, second.path)
        self.assertEqual(len(self.rows()), 3)

    def test_failed_write_keeps_detached_records_in_order_for_retry(self):
        data = dict(run_id='one', response=dict(now='원문'))
        with patch.object(Path, 'open', side_effect=PermissionError()):
            self.assertFalse(self.recorder.append('start', dict(run_id='one')))
            self.assertFalse(self.recorder.append('result', data))
        data['response']['now'] = 'changed later'
        self.assertEqual(self.recorder.snapshot()['pending_count'], 2)
        self.assertEqual(self.recorder.count, 0)
        self.assertTrue(self.recorder.error)
        self.assertTrue(self.recorder.flush())
        self.assertTrue(self.recorder.flush())
        self.assertEqual([r['event'] for r in self.rows()], ['start', 'result'])
        self.assertEqual(self.rows()[1]['response']['now'], '원문')
        self.assertEqual(self.recorder.count, 1)
        self.assertEqual(self.recorder.error, '')

    def test_fsync_failure_rolls_back_partial_event_before_retry(self):
        self.recorder.append('start', dict(run_id='one'))
        with patch('pc_test_app.test_recording.os.fsync', side_effect=OSError()):
            self.assertFalse(self.recorder.append('result', dict(run_id='one')))
        self.assertEqual(len(self.rows()), 1)
        self.assertTrue(self.recorder.flush())
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(self.recorder.count, 1)

    def scene(self):
        camera = SimpleNamespace(error=None)
        desk = SimpleNamespace(viewers=1, active=False, hand_mode=False, camera_source='real', _config=object(),
                               gesture=camera, preview_frame=lambda: True)
        return SceneAnalysis(desk, clock=lambda: 100, recorder=self.recorder)

    def test_start_write_failure_never_starts_capture_or_http_and_blocks_next_run(self):
        scene = self.scene()
        with patch.object(Path, 'open', side_effect=PermissionError()):
            scene.request_now('독서')
        self.assertFalse(scene.manual_pending)
        self.assertIsNone(scene.work)
        self.assertEqual(scene.test['status'], 'error')
        self.assertEqual(scene.test['error'], 'recording_error')
        self.assertFalse(scene.snapshot()['camera_can_analyze'])
        with self.assertRaises(ValueError):
            scene.request_now('독서')
        scene.retry_recording()
        self.assertTrue(scene.test['saved'])
        self.assertTrue(scene.snapshot()['camera_can_analyze'])
        self.assertEqual([r['event'] for r in self.rows()], ['start', 'result'])

    def test_review_links_run_keeps_original_result_and_can_be_corrected(self):
        scene = self.scene()
        scene.request_now('휴대폰 보기')
        scene._finish('completed', response=dict(now='  원문\n그대로  ', valid=True))
        run_id = scene.test['run_id']
        scene.review(run_id, 'correct', 'incorrect', '설명은 맞지만 판정은 다름')
        scene.review(run_id, 'partial', 'correct', '수정 메모')
        rows = self.rows()
        self.assertEqual([r['event'] for r in rows], ['start', 'result', 'review', 'review'])
        self.assertEqual(rows[1]['response']['now'], '  원문\n그대로  ')
        self.assertEqual(rows[2]['run_id'], run_id)
        self.assertEqual(rows[3]['accuracy'], 'partial')
        self.assertEqual(scene.test['notes'], '수정 메모')
        with self.assertRaises(ValueError):
            scene.review('stale-run', 'correct', 'correct', '')
        with self.assertRaises(ValueError):
            scene.review(run_id, 'correct', 'correct', 'x'*2001)
        self.assertEqual(len(self.rows()), 4)

    def test_review_failure_retained_then_retry_acknowledges_saved_state(self):
        scene = self.scene()
        scene.request_now('휴식')
        scene.invalidate(reason='user_cancelled')
        with patch.object(Path, 'open', side_effect=PermissionError()):
            scene.review(scene.test['run_id'], 'unrated', 'unrated', '취소 이유')
        self.assertFalse(scene.test['saved'])
        with self.assertRaises(ValueError):
            scene.review(scene.test['run_id'], 'correct', 'correct', 'not persisted')
        scene.retry_recording()
        self.assertTrue(scene.test['saved'])
        self.assertEqual(self.rows()[-1]['notes'], '취소 이유')


if __name__ == '__main__':
    unittest.main()
