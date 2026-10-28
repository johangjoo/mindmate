"""실장치/네트워크 없이 관절 문맥, 인과 시각, 분리 평가를 검증한다."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
import tempfile
import time
from pathlib import Path

from proactive_v1.pose_context import PoseContext
from proactive_v1.agent import ProactiveAgent
from proactive_v1.clock import FakeClock
from proactive_v1.config import Settings
from proactive_v1.memory import MockMemoryAdapter
from proactive_v1.models import SensorSnapshot, DeliveryReceipt, DeliveryStatus, InterruptibilityFeatures
from proactive_v1.output import MockOutputAdapter
from proactive_v1.predictor import RuleBasedPredictor
from proactive_v1.storage import SQLiteStore

NOW = datetime(2026, 10, 15, tzinfo=timezone.utc)


def points(offset=0):
    result = [SimpleNamespace(x=.4 + offset, y=.4, visibility=0.) for _ in range(33)]
    for i in (11, 12, 13, 14, 15, 16):
        result[i] = SimpleNamespace(x=(.3 if i % 2 else .6) + offset, y=.4 + (i-11)*.03, visibility=1.)
    return result


class PoseTests(unittest.TestCase):
    def test_upper_body_without_hips_and_dwell_gap_occlusion(self):
        tracker = PoseContext()
        values = [tracker.observe(points(), NOW+timedelta(seconds=i)) for i in range(4)]
        self.assertEqual(values[-1]['activity_state'], 'upper_body_still')
        self.assertEqual(values[-1]['upper_body_motion'], 0)
        jitter = tracker.observe(points(.2), NOW+timedelta(seconds=4))
        self.assertEqual(jitter['activity_state'], 'upper_body_still')
        missing = points()
        missing[15].visibility = .1
        self.assertIsNone(tracker.observe(missing, NOW+timedelta(seconds=5))['upper_body_motion'])
        self.assertEqual(tracker.observe(points(), NOW+timedelta(seconds=6))['activity_state'], 'unknown')
        self.assertEqual(tracker.observe(points(), NOW+timedelta(seconds=10))['activity_state'], 'unknown')
        self.assertEqual(tracker.observe(points(), NOW+timedelta(seconds=11), person_count=2)['activity_state'], 'unknown')

    def test_transition_requires_low_current_motion_and_speech_safety(self):
        predictor = RuleBasedPredictor(Settings(pose_context_enabled=True))
        f = InterruptibilityFeatures(NOW, person_present=True, speech_active_now=False,
            camera_data_age_sec=0, audio_data_age_sec=0, upper_body_motion=.01, pose_data_age_sec=0,
            silence_duration_sec=6, activity_transition='upper_body_active->upper_body_still', time_since_transition_sec=3)
        self.assertEqual(predictor.predict(f).value.value, 'YES')
        self.assertEqual(predictor.predict(replace(f, speech_active_now=True)).value.value, 'NO')
        self.assertNotEqual(predictor.predict(replace(f, upper_body_motion=.3)).value.value, 'YES')
        self.assertEqual(predictor.predict(replace(f, upper_body_motion=.8)).value.value, 'NO')

    def test_sparse_pose_does_not_refresh_age_and_unknown_breaks_transition(self):
        from proactive_v1.context import ContextManager
        from proactive_v1.features import FeatureExtractor
        clock = FakeClock(NOW)
        settings = Settings(pose_context_enabled=True)
        context = ContextManager(settings, clock)
        context.ingest(SensorSnapshot(clock.now(), person_count=1, pose_observed=True,
            upper_body_motion=.01, activity_state='upper_body_still'))
        clock.advance(1)
        context.ingest(SensorSnapshot(clock.now(), person_count=1))
        f = FeatureExtractor(settings, clock).extract(context)
        self.assertEqual(f.pose_data_age_sec, 1)
        context.ingest(SensorSnapshot(clock.now(), pose_observed=True, activity_state='unknown'))
        f = FeatureExtractor(settings, clock).extract(context)
        self.assertIsNone(f.upper_body_motion)
        self.assertIsNone(f.activity_state)
        self.assertIsNone(f.activity_transition)

    def test_real_tracker_transitions_and_long_duration_with_bounded_history(self):
        from proactive_v1.context import ContextManager
        from proactive_v1.features import FeatureExtractor
        clock = FakeClock(NOW)
        settings = Settings(pose_context_enabled=True)
        context = ContextManager(settings, clock)
        tracker = PoseContext()
        for i in range(8):
            clock.advance(1)
            data = tracker.observe(points(.15*(i%2)), clock.now(), posture='standing_estimate')
            context.ingest(SensorSnapshot(clock.now(), person_count=1, **data))
        for i in range(7):
            clock.advance(1)
            data = tracker.observe(points(), clock.now(), posture='sitting_estimate')
            context.ingest(SensorSnapshot(clock.now(), person_count=1, **data))
        f = FeatureExtractor(settings, clock).extract(context)
        self.assertEqual(f.activity_transition, 'upper_body_active->upper_body_still')
        self.assertEqual(f.posture_transition, 'standing_estimate->sitting_estimate')
        for i in range(1800):
            clock.advance(1)
            data = tracker.observe(points(), clock.now(), posture='sitting_estimate')
            context.ingest(SensorSnapshot(clock.now(), person_count=1, **data))
        f = FeatureExtractor(settings, clock).extract(context)
        self.assertGreater(f.activity_duration_sec, 1700)
        self.assertLess(len(context.history()), 125)


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.store = SQLiteStore()
        self.clock = FakeClock(NOW)
        self.output = MockOutputAdapter(DeliveryReceipt(DeliveryStatus.ACCEPTED))
        memory = MockMemoryAdapter([dict(memory_id='test', memory_type='task', content='발표 자료 미완료', created_at=NOW.isoformat())])
        self.agent = ProactiveAgent(memory, self.output, self.store, self.clock, Settings())
        for i in range(65):
            self.clock.advance(1)
            self.agent.ingest(SensorSnapshot(self.clock.now(), person_count=1, speech_activity=False))

    def tearDown(self):
        self.store.close()

    def test_calibration_uses_playback_snapshot_and_rejects_missing_or_reversed_times(self):
        import copy
        from proactive_v1.calibration import prepare_samples
        from proactive_v1.tests.test_proactive_v1_pipeline import PersonalizationTests
        row = PersonalizationTests().sample(0)
        row.update(pipeline_schema_version='3.0', initial_decision_at=row['timestamp'],
                   initial_feature_vector=copy.deepcopy(row['feature_vector']),
                   pre_playback_at=row['playback_started_at'], pre_playback_allowed=True,
                   pre_playback_feature_vector=copy.deepcopy(row['feature_vector']))
        row['feature_vector']['speech_ratio_60s'] = .99
        samples, excluded = prepare_samples([row], row['settings'], row['sensor_profile'])
        self.assertFalse(excluded)
        self.assertEqual(samples[0]['features'].speech_ratio_60s, .15)
        row['initial_decision_at'] = row['permission_response_at']
        samples, excluded = prepare_samples([row], row['settings'], row['sensor_profile'])
        self.assertFalse(samples)
        self.assertTrue(excluded)
        row['pre_playback_feature_vector'] = None
        samples, excluded = prepare_samples([row], row['settings'], row['sensor_profile'])
        self.assertFalse(samples)
        self.assertTrue(excluded)

    def test_initial_and_playback_features_are_separate_even_cancelled(self):
        question = self.agent.tick()
        before = self.agent.logger.get(question.output_id)
        self.clock.advance(1)
        self.agent.ingest(SensorSnapshot(self.clock.now(), person_count=1, speech_activity=True))
        self.assertFalse(self.agent.prepare_playback(question.output_id))
        row = self.agent.logger.get(question.output_id)
        self.assertEqual(row['initial_feature_vector'], before['feature_vector'])
        self.assertTrue(row['pre_playback_feature_vector']['speech_active_now'])
        self.assertLess(row['initial_decision_at'], row['pre_playback_at'])
        self.assertFalse(row['pre_playback_allowed'])

    def test_permission_and_three_evaluations_stay_separate(self):
        question = self.agent.tick()
        self.assertTrue(self.agent.prepare_playback(question.output_id))
        self.agent.confirm_delivery(question.output_id, delivered=True)
        self.agent.handle_permission(question.probe_id, 'YES')
        self.agent.record_feedback(question.output_id, '질문은 방해됨', question_timing_label='NO')
        notification = self.agent.tick()
        self.clock.advance(.1)
        self.assertTrue(self.agent.prepare_playback(notification.output_id))
        self.agent.confirm_delivery(notification.output_id, delivered=True)
        self.agent.record_feedback(notification.output_id, '알림 시점 괜찮음', notification_timing_label='YES')
        self.agent.record_feedback(notification.output_id, '내용 유용함', helpfulness_label='YES')
        row = self.agent.logger.get(notification.output_id)
        self.assertEqual(row['notification_timing_label'], 'YES')
        self.assertEqual(row['helpfulness_label'], 'YES')
        self.assertIsNotNone(row['pre_playback_feature_vector'])
        self.assertEqual(self.agent.logger.export_training_data(target='question_timing')[0]['label'], 'NO')
        self.assertEqual(self.agent.logger.export_training_data(target='permission')[0]['label'], 'YES')
        self.assertEqual(self.agent.logger.export_training_data(target='notification_timing')[0]['label'], 'YES')
        with self.assertRaises(ValueError):
            self.agent.record_feedback(question.output_id, '잘못된 대상', helpfulness_label='YES')

    def test_tk_evaluation_writes_only_selected_dimension(self):
        import tkinter as tk
        from tkinter import ttk
        from proactive_v1.dashboard import ProactiveDashboard
        from proactive_v1.storage import DecisionLogger
        try:
            probe = tk.Tk()
            probe.destroy()
        except tk.TclError:
            self.skipTest('GUI 디스플레이 없음')
        root = Path(__file__).resolve().parents[1] / 'runtime' / 'tmp'
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as folder:
            path = Path(folder)/'ui.sqlite3'
            store = SQLiteStore(path)
            logger = DecisionLogger(store)
            row = dict(decision_id='notification', candidate_id=None, timestamp=NOW.isoformat(),
                       delivered_at=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat(), output_kind='NOTIFICATION', delivery_status='DELIVERED',
                       notification_timing_label='YES', helpfulness_label=None)
            logger.log(row)
            dashboard = ProactiveDashboard(path)
            def descendants(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from descendants(child)
            try:
                dashboard._rows = {'notification': row}
                dashboard.selected_id = 'notification'
                dashboard.open_evaluation()
                dialog = next(w for w in dashboard.window.winfo_children() if isinstance(w, tk.Toplevel))
                boxes = [w for w in descendants(dialog) if isinstance(w, ttk.Combobox)]
                self.assertTrue(all(box.get() == '평가 안 함' for box in boxes))
                # 다른 평가 창의 수정은 이 창의 도움 평가로 덮어쓰면 안 된다.
                logger.record_feedback('notification', '다른 창', notification_timing_label='NO')
                boxes[1].set('YES')
                button = next(w for w in descendants(dialog) if isinstance(w, ttk.Button) and w.cget('text') == '평가 저장')
                button.invoke()
                deadline = time.monotonic()+4
                while logger.get('notification').get('helpfulness_label') != 'YES' and time.monotonic() < deadline:
                    dashboard.window.update()
                    time.sleep(.02)
                saved = logger.get('notification')
                self.assertEqual(saved['helpfulness_label'], 'YES')
                self.assertEqual(saved['notification_timing_label'], 'NO')
                while str(button.cget('state')) != 'normal' and time.monotonic() < deadline:
                    dashboard.window.update()
                    time.sleep(.02)
                self.assertTrue(all(box.get() == '평가 안 함' for box in boxes))
                boxes[0].set('YES')
                button.invoke()
                deadline = time.monotonic()+4
                while str(button.cget('state')) != 'normal' and time.monotonic() < deadline:
                    dashboard.window.update()
                    time.sleep(.02)
                logger.record_feedback('notification', '다른 창 재평가', notification_timing_label='NO')
                boxes[1].set('NO')
                button.invoke()
                deadline = time.monotonic()+4
                while str(button.cget('state')) != 'normal' and time.monotonic() < deadline:
                    dashboard.window.update()
                    time.sleep(.02)
                self.assertEqual(logger.get('notification')['helpfulness_label'], 'NO')
                self.assertEqual(logger.get('notification')['notification_timing_label'], 'NO')
                exported = dashboard.history.export('notification_timing_jsonl', Path(folder)/'exports')
                self.assertEqual(exported['rows'], 1)
            finally:
                dashboard.close()
                store.close()


if __name__ == '__main__':
    unittest.main()
