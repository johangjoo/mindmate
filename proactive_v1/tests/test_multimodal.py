"""센서 모델은 Mock으로 대체하고 3.0 특징·사용자 레이블·수집 간격의 연결을 검증한다."""

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from proactive_v1.clock import FakeClock
from proactive_v1.config import Settings
from proactive_v1.context import ContextManager
from proactive_v1.features import FeatureExtractor
from proactive_v1.models import InterruptibilityFeatures, SensorSnapshot, jsonable
from proactive_v1.predictor import RuleBasedPredictor

NOW = datetime(2026, 10, 15, tzinfo=timezone.utc)


class MultimodalTests(unittest.TestCase):
    def features(self):
        return InterruptibilityFeatures(NOW, feature_schema_version='3.0', person_present=True,
            speech_active_now=False, camera_data_age_sec=0, audio_data_age_sec=0,
            silence_duration_sec=30, speech_ratio_60s=0, motion_now=.01,
            motion_change=.001, motion_data_age_sec=0)

    def test_motion_and_change_block_questions_independently(self):
        predictor = RuleBasedPredictor(Settings(require_motion_features=True))
        self.assertEqual(predictor.predict(self.features()).value.value, 'YES')
        for feature in (replace(self.features(), motion_now=.3), replace(self.features(), motion_change=-.1)):
            self.assertEqual(predictor.predict(feature).value.value, 'NO')

    def test_missing_or_stale_motion_never_means_stationary(self):
        predictor = RuleBasedPredictor(Settings(require_motion_features=True))
        for feature in (replace(self.features(), motion_now=None), replace(self.features(), motion_change=None),
                        replace(self.features(), motion_data_age_sec=11)):
            self.assertEqual(predictor.predict(feature).value.value, 'UNKNOWN')

    def test_personalized_motion_range_can_exclude_very_low_motion(self):
        predictor = RuleBasedPredictor(Settings(require_motion_features=True, motion_min_threshold=.02,
                                               motion_block_threshold=.6))
        self.assertEqual(predictor.predict(replace(self.features(), motion_now=.001)).value.value, 'NO')
        self.assertEqual(predictor.predict(replace(self.features(), motion_now=.2)).value.value, 'YES')

    def test_research_can_sample_high_motion_without_changing_rule_prediction(self):
        from proactive_v1.predictor import predict_research_probe
        settings = Settings(require_motion_features=True)
        feature = replace(self.features(), motion_now=.8, motion_change=.6, activity_state='work')
        self.assertEqual(RuleBasedPredictor(settings).predict(feature).value.value, 'NO')
        self.assertEqual(predict_research_probe(feature, settings, 2).value.value, 'YES')
        self.assertEqual(predict_research_probe(replace(feature, speech_active_now=True), settings, 2).value.value, 'NO')
        self.assertEqual(predict_research_probe(replace(feature, motion_now=None), settings, 2).value.value, 'UNKNOWN')

    def test_maximum_motion_limits_allow_saturated_values(self):
        predictor = RuleBasedPredictor(Settings(require_motion_features=True, motion_block_threshold=1, motion_change_threshold=1))
        self.assertEqual(predictor.predict(replace(self.features(), motion_now=1, motion_change=-1)).value.value, 'YES')

    def test_face_missing_keeps_motion_but_clears_old_presence(self):
        clock = FakeClock(NOW)
        settings = Settings(require_motion_features=True)
        context = ContextManager(settings, clock)
        context.ingest(SensorSnapshot(NOW, person_count=1, motion_score=.01, presence_source='body', camera_available=True))
        clock.advance(1)
        context.ingest(SensorSnapshot(clock.now(), motion_score=.03, presence_source='unknown', camera_available=True))
        features = FeatureExtractor(settings, clock).extract(context)
        self.assertIsNone(features.person_present)
        self.assertAlmostEqual(features.motion_now, .03)
        self.assertAlmostEqual(features.motion_change, .02)
        self.assertEqual(features.feature_schema_version, '3.0')

    def test_body_semantic_fields_survive_json_ingest_and_expire(self):
        clock = FakeClock(NOW)
        settings = Settings(require_motion_features=True)
        context = ContextManager(settings, clock)
        self.assertTrue(context.ingest(jsonable(SensorSnapshot(NOW, person_count=1, presence_source='body',
            objects=('chair',), posture='sitting_estimate', sound_event='Music', sound_event_score=.8))))
        f = FeatureExtractor(settings, clock).extract(context)
        self.assertTrue(f.person_present)
        self.assertEqual(f.objects, ('chair',))
        self.assertEqual(f.sound_event, 'Music')
        clock.advance(11)
        f = FeatureExtractor(settings, clock).extract(context)
        self.assertIsNone(f.sound_event)
        self.assertIsNone(f.posture)

    def test_motion_rate_accounts_for_elapsed_time_and_gaps(self):
        from proactive_v1.perception import motion_rate
        self.assertAlmostEqual(motion_rate(.02, .2), motion_rate(.1, 1))
        self.assertIsNone(motion_rate(.1, 4))
        self.assertIsNone(motion_rate(.1, 0))

    def test_failed_sound_event_does_not_inherit_previous_confidence(self):
        clock = FakeClock(NOW)
        settings = Settings()
        context = ContextManager(settings, clock)
        context.ingest(SensorSnapshot(NOW, sound_event='Music', sound_event_score=.95))
        clock.advance(1)
        context.ingest(SensorSnapshot(clock.now(), sound_event='unknown'))
        f = FeatureExtractor(settings, clock).extract(context)
        self.assertIsNone(f.sound_event)
        self.assertIsNone(f.sound_event_score)
        self.assertEqual(f.sound_event_age_sec, 0)

    def test_hidden_knees_do_not_produce_sitting_label(self):
        from proactive_v1.semantic import classify_posture
        points = [SimpleNamespace(x=.5, y=.5, visibility=.9) for _ in range(33)]
        for i in (11, 12):
            points[i].y = .2
        for i in (25, 26, 27, 28):
            points[i].visibility = .1
        self.assertIsNone(classify_posture(points))

    def test_speech_and_waveform_categories_are_not_semantic_guesses(self):
        import numpy as np
        from proactive_v1.perception import acoustic_kind
        self.assertEqual(acoustic_kind(np.zeros(100), False), 'quiet')
        self.assertEqual(acoustic_kind(np.ones(100)*.1, True), 'speech')
        self.assertEqual(acoustic_kind(np.ones(100)*.1, False), 'other_sound')
        self.assertIsNone(acoustic_kind(np.ones(100), None))

    def test_grid_learns_motion_from_user_labels_and_excludes_old_schema(self):
        from proactive_v1.tests.test_proactive_v1_pipeline import PersonalizationTests
        from proactive_v1.calibration import optimize, prepare_samples
        records = []
        for i in range(60):
            label = 'YES' if i % 2 else 'NO'
            r = PersonalizationTests().sample(i, label)
            r['settings']['require_motion_features'] = True
            r['sensor_profile']['profile_version'] = 'laptop-body-v3'
            r['feature_schema_version'] = '3.0'
            r['feature_vector'].update(feature_schema_version='3.0', motion_now=.2 if label == 'YES' else .4,
                motion_change=.01, motion_data_age_sec=.1, silence_duration_sec=30, quiet_sound_duration_sec=30,
                speech_ratio_60s=0)
            records.append(r)
        report = optimize(records, records[0]['settings'], records[0]['sensor_profile'])
        self.assertTrue(report['eligible'], report['reasons'])
        self.assertEqual(report['parameters']['motion_block_threshold'], .3)
        self.assertEqual(report['searched_combinations'], 2521)
        records[0]['feature_schema_version'] = '2.0'
        samples, excluded = prepare_samples(records, records[1]['settings'], records[1]['sensor_profile'])
        self.assertEqual(len(samples), 59)

    def test_grid_learns_to_avoid_low_motion_when_user_says_no(self):
        from proactive_v1.tests.test_proactive_v1_pipeline import PersonalizationTests
        from proactive_v1.calibration import optimize
        records = []
        for i in range(60):
            value = (.001, .2, .7)[i % 3]
            label = 'YES' if i % 3 == 1 else 'NO'
            row = PersonalizationTests().sample(i, label)
            row['settings']['require_motion_features'] = True
            row['sensor_profile']['profile_version'] = 'laptop-body-v3'
            row['feature_schema_version'] = '3.0'
            row['feature_vector'].update(feature_schema_version='3.0', motion_now=value, motion_change=.001,
                motion_data_age_sec=.1, silence_duration_sec=30, quiet_sound_duration_sec=30, speech_ratio_60s=0)
            records.append(row)
        report = optimize(records, records[0]['settings'], records[0]['sensor_profile'])
        self.assertTrue(report['eligible'], report['reasons'])
        self.assertGreater(report['parameters']['motion_min_threshold'], 0)
        self.assertLess(report['parameters']['motion_block_threshold'], .7)

    def test_collection_cooldown_is_short_only_when_explicitly_enabled(self):
        from proactive_v1.storage import SQLiteStore
        from proactive_v1.personalization import PolicyRepository
        from proactive_v1.permission import PermissionManager
        root = Path(__file__).resolve().parents[1]/'runtime'/'tmp'
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as folder:
            store = SQLiteStore(Path(folder)/'test.sqlite3')
            try:
                repo = PolicyRepository(store)
                manager = PermissionManager(store, FakeClock(NOW), Settings())
                self.assertEqual(manager._collection_interval(300), 300)
                state = repo.set_collection(True, 60, repo.current()['revision'], True)
                self.assertEqual(manager._collection_interval(300), 60)
                self.assertTrue(state['continuous'])
                repo.set_collection(False, 60, state['revision'])
                self.assertEqual(manager._collection_interval(300), 300)
            finally:
                store.close()

    def test_continuous_collection_yes_delivers_and_next_interval_creates_new_probe(self):
        from proactive_v1.agent import ProactiveAgent
        from proactive_v1.memory import MockMemoryAdapter
        from proactive_v1.output import MockOutputAdapter
        from proactive_v1.storage import SQLiteStore
        root = Path(__file__).resolve().parents[1]/'runtime'/'tmp'
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as folder:
            store = SQLiteStore(Path(folder)/'test.sqlite3')
            try:
                clock = FakeClock(NOW)
                agent = ProactiveAgent(MockMemoryAdapter([]), MockOutputAdapter(), store, clock,
                                       Settings(require_motion_features=True, require_sound_features=True))
                agent.sensor_profile = {'profile_version': 'laptop-body-v3'}
                repo = agent.policies
                repo.set_collection(True, 60, repo.current()['revision'], True)
                def feed(seconds):
                    for _ in range(seconds):
                        clock.advance(1)
                        agent.ingest(SensorSnapshot(clock.now(), person_count=1, presence_source='body',
                            motion_score=.01, speech_activity=False, sound_rms=.001, objects=('chair',)))
                feed(61)
                first = agent.tick()
                self.assertEqual(first.action.value, 'ASK_PERMISSION')
                self.assertTrue(agent.handle_permission(first.probe_id, '네').accepted)
                delivered = agent.tick()
                self.assertEqual(delivered.action.value, 'INTERVENE')
                self.assertEqual(agent.tick().action.value, 'IGNORE')
                feed(61)
                second = agent.tick()
                self.assertEqual(second.action.value, 'ASK_PERMISSION')
                self.assertNotEqual(first.candidate_id, second.candidate_id)
                self.assertTrue(agent.handle_permission(second.probe_id, '아니요').accepted)
                self.assertEqual(agent.tick().action.value, 'WAIT')
                record = agent.logger.get(second.decision_id)
                self.assertEqual(record['permission_label'], 'NO')
                self.assertEqual(record['interruptibility_prediction'], 'YES')
                self.assertEqual(record['feature_vector']['objects'], ['chair'])
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
