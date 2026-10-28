"""허용 질문 기반 단일 파이프라인의 전달·응답·복구 경계를 검증한다."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import tempfile
import unittest

from proactive_v1.agent import ProactiveAgent
from proactive_v1.clock import FakeClock
from proactive_v1.config import Settings
from proactive_v1.memory import MockMemoryAdapter
from proactive_v1.models import CandidateStatus, DeliveryReceipt, DeliveryStatus, OutputKind, SensorSnapshot
from proactive_v1.output import CallbackOutputAdapter, MockOutputAdapter
from proactive_v1.storage import SQLiteStore


NOW = datetime(2026, 10, 14, 3, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


class PersonalizationTests(unittest.TestCase):
    """실제 장치 없이 레이블 누수, 검증 게이트, 적용/복원을 검증한다."""

    def sample(self, index, label='YES'):
        from dataclasses import replace
        from proactive_v1.models import InterruptibilityFeatures, jsonable
        at = NOW + timedelta(hours=index * 2)
        f = InterruptibilityFeatures(at, person_present=True, person_count=1,
            speech_active_now=False, speech_ratio_60s=.15 if label == 'YES' else .35,
            silence_duration_sec=12, camera_data_age_sec=.1, audio_data_age_sec=.1,
            sound_rms_now=.001, sound_data_age_sec=.1, quiet_sound_duration_sec=12,
            loud_sound_ratio_60s=.05, audio_window_coverage=1, sound_window_coverage=1)
        return {'decision_id': f'p{index}', 'probe_id': f'p{index}', 'output_kind': 'PERMISSION',
            'timestamp': at.isoformat(), 'feature_schema_version': '2.0', 'feature_vector': jsonable(f),
            'settings': jsonable(replace(Settings(), require_sound_features=True)),
            'sensor_profile': {'profile_version': 'laptop-face-v2'},
            'permission_label': label, 'permission_label_source': 'USER',
            'probe_executed': True, 'delivery_status': 'DELIVERED',
            'playback_started_at': at.isoformat(), 'delivered_at': (at+timedelta(seconds=2)).isoformat(),
            'permission_response_at': (at+timedelta(seconds=3)).isoformat()}

    def test_calibration_rejects_unknown_synthetic_old_and_future_features(self):
        from proactive_v1.calibration import prepare_samples
        records = [self.sample(i) for i in range(6)]
        records[1]['permission_label'] = None
        records[2]['sensor_profile']['profile_version'] = 'mock-audio-v2'
        records[3]['feature_schema_version'] = '1.0'
        records[4]['feature_vector']['timestamp'] = (NOW+timedelta(days=9)).isoformat()
        records[5]['delivery_status'] = 'FAILED'
        samples, excluded = prepare_samples(records, records[0]['settings'], records[0]['sensor_profile'])
        self.assertEqual(len(samples), 1)
        self.assertEqual(sum(excluded.values()), 5)

    def test_grid_uses_temporal_holdout_and_does_not_invent_small_data_metrics(self):
        from proactive_v1.calibration import optimize
        records = [self.sample(i, 'YES' if i % 2 else 'NO') for i in range(60)]
        result = optimize(records, records[0]['settings'], records[0]['sensor_profile'])
        self.assertTrue(result['eligible'], result['reasons'])
        self.assertLess(result['split']['train_end'], result['split']['validation_start'])
        self.assertLess(result['validation']['candidate']['loss'], result['validation']['baseline']['loss'])
        small = optimize(records[:2], records[0]['settings'], records[0]['sensor_profile'])
        self.assertFalse(small['eligible'])
        self.assertIsNone(small['validation'])

    def test_holdout_reversal_blocks_application(self):
        from proactive_v1.calibration import optimize
        records = [self.sample(i, 'YES' if i % 2 else 'NO') for i in range(60)]
        for r in records[42:]:
            r['permission_label'] = 'NO' if r['permission_label'] == 'YES' else 'YES'
        result = optimize(records, records[0]['settings'], records[0]['sensor_profile'])
        self.assertFalse(result['eligible'])

    def test_policy_apply_rollback_and_stale_revision(self):
        from proactive_v1.personalization import PolicyRepository
        from proactive_v1.storage import DecisionLogger
        from proactive_v1.calibration import optimize
        store = SQLiteStore()
        try:
            repo = PolicyRepository(store)
            baseline = repo.current()
            records = [self.sample(i, 'YES' if i % 2 else 'NO') for i in range(60)]
            for r in records:
                r['candidate_id'] = 'test'
                DecisionLogger(store).log(r)
                with store.transaction():
                    store.connection.execute('INSERT INTO permission_probes(probe_id,candidate_id,state,created_at) VALUES (?,?,?,?)',
                                             (r['decision_id'], 'test', 'CONSUMED', r['timestamp']))
            report = optimize(records, records[0]['settings'], records[0]['sensor_profile'])
            report['base_revision'] = baseline['revision']
            report_id = repo.save_report(report)
            applied = repo.apply(report_id, baseline['revision'])
            self.assertEqual(applied['overrides'], report['parameters'])
            from proactive_v1.calibration import settings_from_dict
            from proactive_v1.models import InterruptibilityFeatures
            from unittest.mock import Mock
            deployment_time = NOW + timedelta(days=6)
            agent = ProactiveAgent(MockMemoryAdapter([{'memory_id': 'live', 'memory_type': 'task',
                'content': '미완료 작업', 'created_at': NOW.isoformat()}]), MockOutputAdapter(),
                store, FakeClock(deployment_time), settings_from_dict(records[0]['settings']))
            agent.sensor_profile = records[0]['sensor_profile']
            values = {**self.sample(1)['feature_vector'], 'timestamp': deployment_time}
            agent.extractor.extract = Mock(return_value=InterruptibilityFeatures(**values))
            asked = agent.tick()
            self.assertEqual(asked.action.value, 'ASK_PERMISSION')
            self.assertEqual(agent.logger.get(asked.decision_id)['policy']['revision'], applied['revision'])
            with self.assertRaises(ValueError):
                repo.set_collection(True, 300, baseline['revision'])
            restored = repo.restore(baseline['revision'], applied['revision'])
            self.assertEqual(restored['overrides'], {})
            self.assertGreater(restored['revision'], applied['revision'])
        finally:
            store.close()

    def test_collection_assignment_is_stable_and_never_bypasses_speech(self):
        from dataclasses import replace
        from proactive_v1.calibration import settings_from_dict
        from proactive_v1.models import InterruptibilityFeatures
        from unittest.mock import Mock
        store = SQLiteStore()
        try:
            r = self.sample(0)
            base = settings_from_dict(r['settings'])
            agent = ProactiveAgent(MockMemoryAdapter([{'memory_id': 'm', 'memory_type': 'task',
                'content': '미완료 작업', 'created_at': NOW.isoformat()}]), MockOutputAdapter(), store, FakeClock(NOW), base)
            agent.sensor_profile = r['sensor_profile']
            repo = agent.policies
            state = repo.set_collection(True, 300, repo.current()['revision'])
            agent.refresh_candidates(force=True)
            identity = agent.queue.ready(NOW)[0].candidate_id
            one, metadata = repo.policy_for(base, agent.sensor_profile, identity)
            self.assertEqual(metadata, repo.policy_for(base, agent.sensor_profile, identity)[1])
            self.assertEqual(metadata['assignment_probability'], 1/3)
            feature = InterruptibilityFeatures(NOW, person_present=True, speech_active_now=True,
                camera_data_age_sec=0, audio_data_age_sec=0, sound_data_age_sec=0, sound_rms_now=.001,
                silence_duration_sec=25, quiet_sound_duration_sec=25, speech_ratio_60s=.2, loud_sound_ratio_60s=.2)
            agent.extractor.extract = Mock(return_value=feature)
            self.assertEqual(agent.tick().action.value, 'WAIT')
            agent.extractor.extract.return_value = replace(feature, speech_active_now=False)
            question = agent.tick()
            self.assertEqual(question.action.value, 'ASK_PERMISSION')
            log = agent.logger.get(question.decision_id)
            self.assertTrue(log['policy']['collection'])
            self.assertEqual(log['policy']['revision'], state['revision'])
            self.assertEqual(log['settings']['fallback_silence_seconds'], one.fallback_silence_seconds)
        finally:
            store.close()

    def test_collection_question_policy_is_pinned_until_playback(self):
        from unittest.mock import Mock
        from proactive_v1.calibration import settings_from_dict
        from proactive_v1.models import InterruptibilityFeatures
        store = SQLiteStore()
        try:
            r = self.sample(0)
            agent = ProactiveAgent(MockMemoryAdapter([{'memory_id': 'm', 'memory_type': 'task',
                'content': '미완료 작업', 'created_at': NOW.isoformat()}]),
                MockOutputAdapter(DeliveryReceipt(DeliveryStatus.ACCEPTED)), store, FakeClock(NOW), settings_from_dict(r['settings']))
            agent.sensor_profile = r['sensor_profile']
            agent.policies.set_collection(True, 300, agent.policies.current()['revision'])
            feature = InterruptibilityFeatures(NOW, person_present=True, speech_active_now=False,
                camera_data_age_sec=0, audio_data_age_sec=0, sound_data_age_sec=0, sound_rms_now=.001,
                silence_duration_sec=25, quiet_sound_duration_sec=25, speech_ratio_60s=.2, loud_sound_ratio_60s=.2)
            agent.extractor.extract = Mock(return_value=feature)
            question = agent.tick()
            self.assertEqual(question.action.value, 'ASK_PERMISSION')
            self.assertTrue(agent.prepare_playback(question.output_id))
            self.assertEqual(agent.logger.get(question.output_id)['feature_vector']['speech_ratio_60s'], .2)
        finally:
            store.close()

    def test_new_label_invalidates_a_previously_valid_report(self):
        from proactive_v1.personalization import PolicyRepository
        from proactive_v1.storage import DecisionLogger
        store = SQLiteStore()
        try:
            repo = PolicyRepository(store)
            for i in range(60):
                record = {**self.sample(i, 'YES' if i % 2 else 'NO'), 'candidate_id': 'test'}
                DecisionLogger(store).log(record)
                with store.transaction():
                    store.connection.execute('INSERT INTO permission_probes(probe_id,candidate_id,state,created_at) VALUES (?,?,?,?)',
                                             (record['decision_id'], 'test', 'CONSUMED', record['timestamp']))
            report = repo.validate()
            self.assertTrue(report['eligible'])
            changed = DecisionLogger(store).get('p59')
            changed['permission_label'] = 'NO'
            with store.transaction():
                DecisionLogger(store)._update(changed)
            with self.assertRaisesRegex(ValueError, '데이터'):
                repo.apply(report['report_id'], repo.current()['revision'])
            self.assertEqual(repo.current()['overrides'], {})
        finally:
            store.close()

    def test_collection_policy_change_cancels_unplayed_question(self):
        from unittest.mock import Mock
        from proactive_v1.calibration import settings_from_dict
        from proactive_v1.models import InterruptibilityFeatures
        store = SQLiteStore()
        try:
            r = self.sample(0)
            agent = ProactiveAgent(MockMemoryAdapter([{'memory_id': 'm', 'memory_type': 'task',
                'content': '미완료 작업', 'created_at': NOW.isoformat()}]),
                MockOutputAdapter(DeliveryReceipt(DeliveryStatus.ACCEPTED)), store, FakeClock(NOW), settings_from_dict(r['settings']))
            agent.sensor_profile = r['sensor_profile']
            agent.policies.set_collection(True, 300, agent.policies.current()['revision'])
            feature = InterruptibilityFeatures(NOW, person_present=True, speech_active_now=False,
                camera_data_age_sec=0, audio_data_age_sec=0, sound_data_age_sec=0, sound_rms_now=.001,
                silence_duration_sec=25, quiet_sound_duration_sec=25, speech_ratio_60s=.2, loud_sound_ratio_60s=.2)
            agent.extractor.extract = Mock(return_value=feature)
            question = agent.tick()
            agent.policies.set_collection(False, 300, agent.policies.current()['revision'])
            self.assertFalse(agent.prepare_playback(question.output_id))
            self.assertEqual(agent.logger.get(question.output_id)['delivery_status'], 'FAILED')
        finally:
            store.close()

    def test_personalization_gui_collect_validate_apply_and_restore(self):
        import time
        import tkinter as tk
        from proactive_v1.dashboard import ProactiveDashboard
        from proactive_v1.storage import DecisionLogger
        try:
            root = tk.Tk()
            root.destroy()
        except tk.TclError:
            self.skipTest('GUI 디스플레이 없음')
        folder = ROOT / 'runtime' / 'tmp'
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as temporary:
            path = Path(temporary) / 'personalization.sqlite3'
            store = SQLiteStore(path)
            for i in range(60):
                record = {**self.sample(i, 'YES' if i % 2 else 'NO'), 'candidate_id': 'test'}
                DecisionLogger(store).log(record)
                with store.transaction():
                    store.connection.execute('INSERT INTO permission_probes(probe_id,candidate_id,state,created_at) VALUES (?,?,?,?)',
                                             (record['decision_id'], 'test', 'CONSUMED', record['timestamp']))
            store.close()
            dashboard = ProactiveDashboard(path)
            dashboard.open_tuning()
            panel = dashboard.tuning_panel
            def wait_job():
                deadline = time.monotonic()+6
                while panel.future and time.monotonic() < deadline:
                    dashboard.window.update()
                    time.sleep(.02)
                self.assertIsNone(panel.future)
                self.assertNotIn('처리하지 못했습니다', panel.status.cget('text'))
            try:
                wait_job()
                initial = panel.data['state']['revision']
                self.assertEqual(panel.data['sample_count'], 60)
                panel.collection.set(True)
                panel._collection()
                wait_job()
                self.assertTrue(panel.data['state']['collection'])
                panel.submit('validate')
                wait_job()
                self.assertTrue(panel.data['report']['eligible'])
                self.assertFalse(panel.apply_button.instate(['disabled']))
                panel._apply()
                wait_job()
                self.assertTrue(panel.data['state']['overrides'])
                self.assertFalse(panel.data['state']['collection'])
                panel.submit('restore', initial, panel.data['state']['revision'])
                wait_job()
                self.assertEqual(panel.data['state']['overrides'], {})
                self.assertTrue(panel.status.winfo_ismapped())
            finally:
                dashboard.close()

    def test_collection_trial_completion_never_updates_remote_memory(self):
        from unittest.mock import Mock
        store = SQLiteStore()
        try:
            memory = MockMemoryAdapter([])
            memory.mark_completed = Mock(return_value=True)
            agent = ProactiveAgent(memory, MockOutputAdapter(), store, FakeClock(NOW))
            identity = agent.policies.add_trial_candidate()
            with self.assertRaises(ValueError):
                agent.policies.add_trial_candidate()
            self.assertTrue(agent.handle_completion(identity, '완료했어'))
            memory.mark_completed.assert_not_called()
            self.assertEqual(agent.retry_completion_sync(), 0)
            row = store.connection.execute('SELECT memory_sync_status FROM candidates WHERE candidate_id=?', (identity,)).fetchone()
            self.assertEqual(row['memory_sync_status'], 'NOT_REQUIRED')
        finally:
            store.close()


class DashboardDataTests(unittest.TestCase):
    """화면용 읽기/필터/JSON 저장은 장치나 API 없이 실제 SQLite로 검증한다."""

    def setUp(self):
        temporary = ROOT / 'runtime' / 'tmp'
        temporary.mkdir(parents=True, exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(dir=temporary)
        self.path = Path(self.directory.name) / 'dashboard.sqlite3'
        self.store = SQLiteStore(self.path)
        from proactive_v1.storage import DecisionLogger
        self.logger = DecisionLogger(self.store)
        for index in range(4):
            self.logger.log({'decision_id': f'd{index}', 'candidate_id': None,
                'timestamp': (NOW + timedelta(seconds=index)).isoformat(),
                'feature_schema_version': '1.0' if index == 0 else '2.0',
                'feature_vector': {'speech_active_now': False, 'sound_rms_now': None if index == 0 else .002},
                'interruptibility_prediction': 'YES', 'prediction_reason': '조용함',
                'final_decision': 'ASK_PERMISSION' if index < 2 else 'WAIT',
                'output_kind': 'PERMISSION' if index < 2 else None,
                'permission_label': 'NO' if index == 0 else None,
                'permission_label_source': 'USER' if index == 0 else None})

    def tearDown(self):
        self.store.close()
        self.directory.cleanup()

    def test_history_is_bounded_paginated_and_reads_updated_label(self):
        from proactive_v1.dashboard_data import DecisionHistory
        reader = DecisionHistory(self.path)
        latest = reader.read_page(limit=2)
        self.assertEqual([r['decision_id'] for r in latest['records']], ['d3', 'd2'])
        self.assertEqual(latest['latest_sequence'], 4)
        older = reader.read_page(limit=2, before_rowid=latest['next_before_rowid'])
        self.assertEqual([r['decision_id'] for r in older['records']], ['d1', 'd0'])
        record = self.logger.get('d1')
        record['permission_label'] = 'YES'
        with self.store.transaction():
            self.logger._update(record)
        labelled = reader.read_page(filter_name='labelled')
        self.assertEqual([r['permission_label'] for r in labelled['records']], ['YES', 'NO'])

    def test_reading_does_not_create_missing_database(self):
        from proactive_v1.dashboard_data import DecisionHistory
        path = Path(self.directory.name) / 'missing.sqlite3'
        with self.assertRaises(FileNotFoundError):
            DecisionHistory(path).read_page()
        self.assertFalse(path.exists())

    def test_json_export_preserves_features_and_never_fills_unknown_labels(self):
        from proactive_v1.dashboard_data import DecisionHistory
        destination = Path(self.directory.name) / 'exports'
        reader = DecisionHistory(self.path)
        first = reader.export('all_json', destination)
        second = reader.export('all_json', destination)
        self.assertNotEqual(first['path'], second['path'])
        records = json.loads(Path(first['path']).read_text(encoding='utf-8'))
        self.assertEqual(len(records), 4)
        self.assertIsNone(records[-1]['permission_label'])
        labelled = reader.export('permission_jsonl', destination)
        rows = [json.loads(line) for line in Path(labelled['path']).read_text(encoding='utf-8').splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['label'], 'NO')
        self.assertEqual(rows[0]['feature_schema_version'], '1.0')
        self.assertIsNone(rows[0]['feature_vector']['sound_rms_now'])

    def test_dashboard_formats_unknown_and_marks_legacy_vad(self):
        from proactive_v1.dashboard_data import display_value, history_values
        self.assertEqual(display_value(None), 'UNKNOWN')
        self.assertEqual(display_value(False), '아니오')
        old = self.logger.get('d0')
        values = history_values(old)
        self.assertIn('혼합', values[2])
        self.assertEqual(values[3], 'UNKNOWN')

    def test_export_cannot_write_outside_project(self):
        from proactive_v1.dashboard_data import DecisionHistory
        with self.assertRaises(ValueError):
            DecisionHistory(self.path).export('all_json', ROOT.parent.parent / 'not-allowed')

    def test_gui_displays_live_values_selected_json_and_export(self):
        """실제 Tk를 열어 갱신/선택/내보내기를 확인한다. 카메라/API는 사용하지 않는다."""
        import tkinter as tk
        import time
        try:
            probe = tk.Tk()
            probe.destroy()
        except tk.TclError:
            self.skipTest('이 환경에는 GUI 디스플레이가 없습니다.')
        from proactive_v1.dashboard import ProactiveDashboard
        from proactive_v1.models import InterruptibilityFeatures, Prediction, PredictionValue
        try:
            dashboard = ProactiveDashboard(self.path, live=True)
        except RuntimeError:
            self.skipTest('Tk 데스크톱을 사용할 수 없습니다.')
        original_export = dashboard.history.export
        dashboard.history.export = lambda kind, stop=None: original_export(kind, Path(self.directory.name)/'exports', stop)
        def pump_until(predicate):
            deadline = time.monotonic() + 4
            while not predicate() and time.monotonic() < deadline:
                dashboard.window.update()
                time.sleep(.02)
            self.assertTrue(predicate())
        try:
            feature = InterruptibilityFeatures(NOW, speech_active_now=False, sound_rms_now=.03,
                                               sound_dbfs_now=-30.46, loud_sound_now=True)
            from types import SimpleNamespace
            frame = SimpleNamespace(tobytes=lambda: bytes((127, 128, 129)) * (320 * 240))
            dashboard.update(frame, feature, Prediction(PredictionValue.NO, '현재 소리 크기가 높습니다.'))
            self.assertIsNotNone(dashboard.image_label.image)
            dashboard._last_paint = 0
            dashboard.update(None, feature, Prediction(PredictionValue.NO, '현재 소리 크기가 높습니다.'))
            self.assertEqual(dashboard.fields['rms'].cget('text'), '0.0300')
            self.assertEqual(dashboard.fields['vad'].cget('text'), '아니오')
            self.assertIn('NO', dashboard.prediction.cget('text'))
            self.assertEqual(dashboard.image_label.cget('image'), '')
            self.assertIn('프레임 없음', dashboard.image_label.cget('text'))
            pump_until(lambda: len(dashboard.tree.get_children()) == 4)
            dashboard.tree.selection_set('d0')
            dashboard._select()
            pump_until(lambda: '"decision_id": "d0"' in dashboard.details.get('1.0','end'))
            self.assertIn('"permission_label": "NO"', dashboard.details.get('1.0','end'))
            dashboard._export('all_json')
            pump_until(lambda: dashboard.last_export is not None)
            self.assertEqual(len(json.loads(Path(dashboard.last_export).read_text(encoding='utf-8'))), 4)
            # 상단 관측과 하단 저장 경로가 실제 창 내부에 배치되었는지 확인한다.
            self.assertTrue(dashboard.graph.winfo_ismapped())
            self.assertTrue(dashboard.export_status.winfo_ismapped())
            self.assertLess(dashboard.export_status.winfo_rooty(), dashboard.window.winfo_rooty()+dashboard.window.winfo_height())
        finally:
            dashboard.close()

    def test_slow_json_file_write_does_not_block_live_database_commit(self):
        """파일 저장이 느려도 Agent의 SQLite commit을 오래 막지 않는다."""
        import threading
        from unittest.mock import patch
        from proactive_v1.dashboard_data import DecisionHistory
        writing, release, committed = threading.Event(), threading.Event(), threading.Event()
        original_open = Path.open
        errors = []
        class SlowFile:
            def __init__(self, file): self.file = file
            def __enter__(self): return self
            def __exit__(self, *args): self.file.close()
            def write(self, text):
                if text.startswith('{') and not writing.is_set():
                    writing.set()
                    release.wait(4)
                return self.file.write(text)
        def slow_open(path, *args, **kwargs):
            file = original_open(path, *args, **kwargs)
            return SlowFile(file) if str(path).endswith('.json.tmp') else file
        def export():
            try:
                DecisionHistory(self.path).export('all_json', Path(self.directory.name)/'exports')
            except Exception as exc:
                errors.append(exc)
        def write():
            self.logger.log({'decision_id':'during-export','candidate_id':None,'timestamp':NOW.isoformat()})
            committed.set()
        worker = writer = None
        with patch.object(Path, 'open', new=slow_open):
            try:
                worker = threading.Thread(target=export)
                worker.start()
                self.assertTrue(writing.wait(2))
                writer = threading.Thread(target=write)
                writer.start()
                self.assertTrue(committed.wait(.5))
            finally:
                release.set()
                if worker: worker.join(3)
                if writer: writer.join(3)
        self.assertFalse(errors)


class LaptopBoundaryTests(unittest.TestCase):
    """실장치는 자동 테스트에서 열지 않고 연결의 중요한 경계만 검증한다."""

    def test_no_face_does_not_claim_user_absence(self):
        from proactive_v1.laptop_sensors import observed_people
        self.assertIsNone(observed_people(0))
        self.assertEqual(observed_people(2), 2)

    def test_device_settings_reject_unknown_and_wrong_types(self):
        from proactive_v1.laptop import LaptopSettings
        with self.assertRaises(ValueError):
            LaptopSettings(camera_index=True)
        with self.assertRaises(ValueError):
            LaptopSettings(audio_block_seconds=10)

    def test_bounded_audio_overflow_is_unknown_not_silence(self):
        from proactive_v1.laptop_sensors import AudioMailbox
        box = AudioMailbox(max_blocks=2)
        box.push('first', NOW, False)
        box.push('second', NOW, False)
        box.push('third', NOW, False)
        packets, gap = box.drain()
        self.assertTrue(gap)
        self.assertEqual(len(packets), 2)
        box.push('bad', NOW, True)
        packets, gap = box.drain()
        self.assertTrue(gap)

    def test_voice_buffers_generation_until_actual_playback(self):
        from proactive_v1.laptop_voice import ResponseAudioBuffer
        buffer = ResponseAudioBuffer(max_bytes=8)
        self.assertTrue(buffer.start('r1', 'out1'))
        self.assertTrue(buffer.append('r1', b'\0\0\1\0'))
        self.assertIsNone(buffer.finish('other', True))
        self.assertEqual(buffer.finish('r1', True), ('out1', b'\0\0\1\0'))
        self.assertIsNone(buffer.finish('r1', True))

    def test_output_overflow_and_failed_generation_cannot_be_played(self):
        from proactive_v1.laptop_voice import ResponseAudioBuffer
        buffer = ResponseAudioBuffer(max_bytes=2)
        buffer.start('r1', 'out1')
        self.assertFalse(buffer.append('r1', b'\0\0\0\0'))
        self.assertEqual(buffer.finish('r1', True), ('out1', None))
        buffer.start('r2', 'out2')
        buffer.append('r2', b'\0\0')
        self.assertEqual(buffer.finish('r2', False), ('out2', None))

    def test_session_vad_never_answers_automatically(self):
        from proactive_v1.laptop_voice import session_update
        event = session_update('coral', 'gpt-4o-mini-transcribe', .5)
        settings = event['session']['audio']['input']
        self.assertFalse(settings['turn_detection']['create_response'])
        self.assertFalse(settings['turn_detection']['interrupt_response'])
        self.assertEqual(settings['transcription']['language'], 'ko')
        self.assertEqual(settings['format']['rate'], 24000)

    def test_voice_rejects_automatically_responding_session(self):
        from proactive_v1.laptop import LaptopSettings
        from proactive_v1.laptop_voice import LaptopVoice
        voice = LaptopVoice(LaptopSettings(), lambda event: None)
        voice.handle_event({'type': 'session.updated', 'session': {'audio': {'input': {
                           'turn_detection': {'create_response': True, 'interrupt_response': False}}}}})
        self.assertFalse(voice.is_ready())
        self.assertTrue(voice.stop.is_set())

    def test_voice_does_not_accept_second_generation_while_busy(self):
        from types import SimpleNamespace
        from proactive_v1.laptop import LaptopSettings
        from proactive_v1.laptop_voice import LaptopVoice
        voice = LaptopVoice(LaptopSettings(), lambda event: None)
        voice._ws = SimpleNamespace(send=lambda event: None)
        voice._ready.set()
        voice.send_event({'type': 'response.create', 'event_id': 'first'})
        self.assertFalse(voice.is_ready())
        with self.assertRaises(ConnectionError):
            voice.send_event({'type': 'response.create', 'event_id': 'second'})

    def test_delayed_microphone_packet_captured_during_playback_stays_blocked(self):
        from proactive_v1.laptop import LaptopSettings
        from proactive_v1.laptop_voice import LaptopVoice
        from datetime import datetime, timezone
        voice = LaptopVoice(LaptopSettings(), lambda event: None)
        voice._ready.set()
        voice._input_cutoff = datetime.now(timezone.utc)
        self.assertFalse(voice.audio_ready(voice._input_cutoff - timedelta(seconds=.5)))
        self.assertTrue(voice.audio_ready(voice._input_cutoff + timedelta(seconds=.01)))


class AudioFeatureTests(unittest.TestCase):
    """VAD와 소리 크기를 분리하고, 누락/불규칙 표본/레이블 보존을 확인한다."""

    def setUp(self):
        from proactive_v1.context import ContextManager
        from proactive_v1.features import FeatureExtractor
        self.clock = FakeClock(NOW)
        self.settings = Settings(window_seconds=10, fallback_silence_seconds=5, quiet_seconds=2,
                                 require_sound_features=True)
        self.context = ContextManager(self.settings, self.clock)
        self.extractor = FeatureExtractor(self.settings, self.clock)

    def observe(self, seconds, speech=False, rms=.002):
        self.clock.advance(seconds)
        self.assertTrue(self.context.ingest(SensorSnapshot(self.clock.now(), person_count=1,
                          speech_activity=speech, sound_rms=rms)))

    def test_large_non_speech_sound_does_not_inflate_vad_ratio(self):
        self.observe(0, rms=.03)
        for _ in range(6):
            self.observe(1, rms=.03)
        features = self.extractor.extract(self.context)
        self.assertFalse(features.speech_active_now)
        self.assertEqual(features.speech_ratio_60s, 0)
        self.assertEqual(features.sound_rms_now, .03)
        self.assertTrue(features.loud_sound_now)
        self.assertEqual(features.loud_sound_ratio_60s, 1)
        self.assertEqual(features.quiet_sound_duration_sec, 0)
        self.assertEqual(features.feature_schema_version, '2.0')
        from proactive_v1.predictor import RuleBasedPredictor
        prediction = RuleBasedPredictor(self.settings).predict(features)
        self.assertEqual(prediction.value.value, 'NO')
        self.assertIn('소리', prediction.reason)

    def test_vad_blocks_even_when_rms_is_low(self):
        self.observe(0, speech=True)
        features = self.extractor.extract(self.context)
        self.assertFalse(features.loud_sound_now)
        from proactive_v1.predictor import RuleBasedPredictor
        self.assertEqual(RuleBasedPredictor(self.settings).predict(features).value.value, 'NO')

    def test_separately_observed_quiet_audio_can_be_yes(self):
        for index in range(7):
            self.observe(0 if index == 0 else 1)
        from proactive_v1.predictor import RuleBasedPredictor
        features = self.extractor.extract(self.context)
        self.assertEqual(RuleBasedPredictor(self.settings).predict(features).value.value, 'YES')
        self.assertAlmostEqual(features.sound_dbfs_now, -53.9794, places=3)

    def test_irregular_rms_average_uses_elapsed_time(self):
        self.observe(0, rms=.01)
        self.observe(2, rms=.03)
        self.observe(4, rms=.002)
        features = self.extractor.extract(self.context)
        self.assertAlmostEqual(features.mean_sound_rms_60s, (.01 * 2 + .03 * 4) / 6)
        self.assertAlmostEqual(features.loud_sound_ratio_60s, 4 / 6)

    def test_missing_sound_is_unknown_and_zero_dbfs_is_json_safe(self):
        self.observe(0, rms=None)
        features = self.extractor.extract(self.context)
        from proactive_v1.predictor import RuleBasedPredictor
        self.assertEqual(RuleBasedPredictor(self.settings).predict(features).value.value, 'UNKNOWN')
        self.observe(1, rms=0)
        features = self.extractor.extract(self.context)
        self.assertIsNone(features.sound_dbfs_now)
        from proactive_v1.models import jsonable
        json.dumps(jsonable(features), allow_nan=False)

    def test_rms_does_not_refresh_old_vad_or_survive_channel_stop(self):
        self.observe(0)
        self.clock.advance(11)
        self.context.ingest(SensorSnapshot(self.clock.now(), person_count=1, sound_rms=.002))
        features = self.extractor.extract(self.context)
        self.assertIsNone(features.speech_active_now)
        self.assertEqual(features.sound_data_age_sec, 0)
        self.clock.advance(1)
        self.context.ingest(SensorSnapshot(self.clock.now(), audio_available=False))
        features = self.extractor.extract(self.context)
        self.assertIsNone(features.sound_rms_now)
        self.assertIsNone(features.loud_sound_now)

    def test_snapshot_rejects_invalid_rms(self):
        for rms in (-1, float('nan'), float('inf'), True, 2):
            with self.subTest(rms=rms), self.assertRaises(ValueError):
                SensorSnapshot(NOW, sound_rms=rms)

    def test_laptop_adapter_keeps_large_sound_separate_from_vad(self):
        from proactive_v1.laptop_sensors import audio_snapshot
        snapshot = audio_snapshot(NOW, vad_active=False, rms=.03, available=True)
        self.assertFalse(snapshot.speech_activity)
        self.assertEqual(snapshot.sound_rms, .03)
        muted = audio_snapshot(NOW, vad_active=False, rms=.03, available=False)
        self.assertIsNone(muted.speech_activity)
        self.assertIsNone(muted.sound_rms)
        self.assertFalse(muted.audio_available)

    def test_sound_threshold_is_configurable(self):
        from dataclasses import replace
        from proactive_v1.features import FeatureExtractor
        from proactive_v1.predictor import RuleBasedPredictor
        self.observe(0, rms=.02)
        lower = self.extractor.extract(self.context)
        self.assertTrue(lower.loud_sound_now)
        self.assertEqual(RuleBasedPredictor(self.settings).predict(lower).value.value, 'NO')
        higher_settings = replace(self.settings, sound_block_rms=.03)
        higher = FeatureExtractor(higher_settings, self.clock).extract(self.context)
        self.assertFalse(higher.loud_sound_now)

    def test_sound_gap_does_not_count_as_quiet(self):
        self.observe(0)
        self.observe(6)
        features = self.extractor.extract(self.context)
        self.assertEqual(features.quiet_sound_duration_sec, 0)
        self.assertEqual(features.silence_duration_sec, 0)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        temporary = ROOT / "runtime" / "tmp"
        temporary.mkdir(parents=True, exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(dir=temporary)
        self.path = Path(self.directory.name) / "pipeline.sqlite3"
        self.store = SQLiteStore(self.path)
        self.clock = FakeClock(NOW)
        self.settings = Settings(cooldown_seconds=10, permission_timeout_seconds=8,
                                 permission_grant_seconds=10, decline_retry_seconds=20,
                                 unanswered_retry_seconds=15, retry_seconds=3)
        self.memory = MockMemoryAdapter([{"memory_id": "m1", "memory_type": "task",
            "content": "내일 오전 9시 발표 자료 미완료", "importance": 5, "created_at": NOW.isoformat()}])
        self.output = MockOutputAdapter()
        self.agent = ProactiveAgent(self.memory, self.output, self.store, self.clock, self.settings)

    def tearDown(self):
        self.store.close()
        self.directory.cleanup()

    def observe(self, seconds=0, **changes):
        self.clock.advance(seconds)
        values = dict(person_count=1, speech_activity=False, activity_state="break")
        values.update(changes)
        self.assertTrue(self.agent.ingest(SensorSnapshot(self.clock.now(), **values)))

    def ready(self):
        self.observe(activity_state="work")
        for _ in range(6):
            self.observe(1)

    def ask(self):
        self.ready()
        result = self.agent.tick()
        self.assertEqual(result.action.value, "ASK_PERMISSION")
        self.assertIsNotNone(result.probe_id)
        return result

    def restart(self):
        self.store.close()
        self.store = SQLiteStore(self.path)
        self.agent = ProactiveAgent(self.memory, self.output, self.store, self.clock, self.settings)

    def test_busy_wait_then_permission_yes_then_notification(self):
        self.observe(activity_state="work")
        self.assertEqual(self.agent.tick().action.value, "WAIT")
        question = self.ask()
        self.assertEqual(self.output.messages[0].kind, OutputKind.PERMISSION)
        self.assertNotIn("발표", self.output.messages[0].content)
        self.assertEqual(self.agent.queue.get(question.candidate_id).status, CandidateStatus.PENDING)
        response = self.agent.handle_permission(question.probe_id, "네", response_id="turn-1")
        self.assertEqual(response.label.value, "YES")
        self.assertTrue(response.accepted)
        self.assertEqual(self.agent.queue.get(question.candidate_id).status, CandidateStatus.PENDING)
        notification = self.agent.tick()
        self.assertEqual(notification.action.value, "INTERVENE")
        self.assertEqual(self.output.messages[1].kind, OutputKind.NOTIFICATION)
        self.assertIn("발표", self.output.messages[1].content)
        self.assertEqual(self.agent.queue.get(question.candidate_id).status, CandidateStatus.DELIVERED)
        self.assertEqual(self.agent.tick().action.value, "IGNORE")

    def test_laptop_voice_ack_and_transcribed_yes_drive_same_agent(self):
        """실제 호스트 경로를 통과하되 소켓/스피커는 Mock으로 대체한다."""
        import base64
        from types import SimpleNamespace
        from proactive_v1.laptop import LaptopSettings
        from proactive_v1.laptop_voice import LaptopVoice
        from proactive_v1.output import RealtimeOutputAdapter
        from proactive_v1.runtime import ProactiveRuntime
        sent, played, emitted = [], [], []
        voice = LaptopVoice(LaptopSettings(echo_tail_seconds=0), emitted.append,
                            lambda pcm, device, stop: played.append(pcm) or True)
        voice._ws = SimpleNamespace(send=lambda event: sent.append(json.loads(event)))
        voice._ready.set()
        voice.runtime = ProactiveRuntime(self.agent)
        self.agent.output = RealtimeOutputAdapter(voice.send_event, voice.is_ready)
        question = self.ask()

        def generated(output, response_id):
            voice.handle_event({'type': 'response.created', 'response': {'id': response_id,
                                'metadata': {'proactive_output_id': output.output_id}}})
            voice.handle_event({'type': 'response.output_audio.delta', 'response_id': response_id,
                                'delta': base64.b64encode(b'\0\0' * 20).decode()})
            voice.handle_event({'type': 'response.done', 'response': {'id': response_id, 'status': 'completed'}})

        generated(question, 'r1')
        self.assertEqual(self.agent.permission.active()['state'], 'REQUESTED')
        self.assertFalse(played)  # 생성 완료는 재생 완료가 아니다.
        output_id, pcm = voice._play_queue.get_nowait()
        voice.play_output(output_id, pcm)
        self.assertEqual(self.agent.permission.active()['state'], 'AWAITING_RESPONSE')
        voice.handle_event({'type': 'input_audio_buffer.speech_started', 'item_id': 'real-turn'})
        voice.handle_event({'type': 'input_audio_buffer.speech_stopped', 'item_id': 'real-turn'})
        voice.handle_event({'type': 'conversation.item.input_audio_transcription.completed',
                            'item_id': 'real-turn', 'transcript': '네.'})
        self.assertEqual(self.agent.permission.active()['state'], 'GRANTED')
        notification = self.agent.tick()
        self.assertEqual(notification.action.value, 'INTERVENE')
        generated(notification, 'r2')
        self.assertEqual(self.agent.queue.get(question.candidate_id).status, CandidateStatus.PENDING)
        voice.play_output(*voice._play_queue.get_nowait())
        self.assertEqual(self.agent.queue.get(question.candidate_id).status, CandidateStatus.DELIVERED)
        self.assertEqual(len(played), 2)
        self.assertEqual(self.agent.logger.export_training_data()[0]['permission_label'], 'YES')

    def test_laptop_playback_gate_blocks_changed_presence(self):
        from proactive_v1.laptop import LaptopSettings
        from proactive_v1.laptop_voice import LaptopVoice
        self.agent.output = MockOutputAdapter(DeliveryReceipt(DeliveryStatus.ACCEPTED))
        question = self.ask()
        self.observe(1, person_count=None, camera_available=False)
        played = []
        voice = LaptopVoice(LaptopSettings(), lambda event: None,
                            lambda *args: played.append(True) or True)
        from proactive_v1.runtime import ProactiveRuntime
        voice.runtime = ProactiveRuntime(self.agent)
        voice._ready.set()
        voice.play_output(question.output_id, b'\0\0')
        self.assertFalse(played)
        self.assertEqual(self.agent.logger.get(question.output_id)['delivery_status'], 'FAILED')

    def test_sensor_profile_remains_distinct_in_training_export(self):
        self.agent.sensor_profile = {'profile_version': 'laptop-face-v1', 'person_count': 'visible_face_lower_bound'}
        question = self.ask()
        self.agent.handle_permission(question.probe_id, '네')
        row = self.agent.logger.export_training_data()[0]
        self.assertEqual(row['sensor_profile']['profile_version'], 'laptop-face-v1')
        self.assertEqual(row['permission_label'], 'YES')

    def test_late_generated_audio_is_known_unplayed_instead_of_permanent_unknown(self):
        from proactive_v1.laptop import LaptopSettings
        from proactive_v1.laptop_voice import LaptopVoice
        from proactive_v1.runtime import ProactiveRuntime
        self.agent.output = MockOutputAdapter(DeliveryReceipt(DeliveryStatus.ACCEPTED))
        question = self.ask()
        self.clock.advance(31)
        self.agent.permission.expire()
        self.assertEqual(self.agent.permission.active()['state'], 'UNRESOLVED')
        played = []
        voice = LaptopVoice(LaptopSettings(), lambda event: None,
                            lambda *args: played.append(True) or True)
        voice.runtime = ProactiveRuntime(self.agent)
        voice._ready.set()
        voice.play_output(question.output_id, b'\0\0')
        self.assertFalse(played)
        self.assertEqual(self.agent.logger.get(question.output_id)['delivery_status'], 'FAILED')
        self.assertIsNone(self.agent.permission.active())

    def test_duplicate_laptop_playback_keeps_delivered_ack(self):
        from proactive_v1.laptop import LaptopSettings
        from proactive_v1.laptop_voice import LaptopVoice
        from proactive_v1.runtime import ProactiveRuntime
        question = self.ask()  # 기존 Mock이 실제 전달 ACK까지 기록한다.
        voice = LaptopVoice(LaptopSettings(), lambda event: None)
        voice.runtime = ProactiveRuntime(self.agent)
        voice._ready.set()
        voice.play_output(question.output_id, b'\0\0')
        self.assertEqual(self.agent.logger.get(question.output_id)['delivery_status'], 'DELIVERED')

    def test_cancelled_question_releases_voice_reservation_when_generation_finishes(self):
        from types import SimpleNamespace
        from proactive_v1.laptop import LaptopSettings
        from proactive_v1.laptop_voice import LaptopVoice
        from proactive_v1.runtime import ProactiveRuntime
        from proactive_v1.output import RealtimeOutputAdapter
        voice = LaptopVoice(LaptopSettings(), lambda event: None)
        voice._ws = SimpleNamespace(send=lambda event: None)
        voice._ready.set()
        voice.runtime = ProactiveRuntime(self.agent)
        self.agent.output = RealtimeOutputAdapter(voice.send_event, voice.is_ready)
        question = self.ask()
        self.agent.queue.set_status(question.candidate_id, CandidateStatus.CANCELLED)
        self.agent.permission.expire()
        voice.handle_event({'type': 'response.created', 'response': {'id': 'cancelled-response',
            'metadata': {'proactive_output_id': question.output_id}}})
        voice.handle_event({'type': 'response.done', 'response': {'id': 'cancelled-response', 'status': 'completed'}})
        self.assertTrue(voice.is_ready())
        self.assertEqual(self.agent.logger.get(question.output_id)['delivery_status'], 'FAILED')

    def test_permission_yes_does_not_override_large_sound(self):
        from dataclasses import replace
        settings = replace(self.settings, require_sound_features=True)
        self.agent = ProactiveAgent(self.memory, self.output, self.store, self.clock, settings)
        self.observe(activity_state='work', sound_rms=.002)
        for _ in range(6):
            self.observe(1, sound_rms=.002)
        question = self.agent.tick()
        self.assertEqual(question.action.value, 'ASK_PERMISSION')
        self.agent.handle_permission(question.probe_id, '네')
        self.observe(1, sound_rms=.03)
        self.assertEqual(self.agent.tick().action.value, 'WAIT')
        self.assertEqual(len(self.output.messages), 1)
        self.observe(1, sound_rms=.002)
        notification = self.agent.tick()
        self.assertEqual(notification.action.value, 'INTERVENE')
        self.assertEqual(self.agent.logger.get(notification.output_id)['feature_vector']['sound_rms_now'], .002)
        row = self.agent.logger.export_training_data()[0]
        self.assertEqual(row['permission_label'], 'YES')
        self.assertFalse(row['feature_vector']['speech_active_now'])
        self.assertEqual(row['feature_vector']['sound_rms_now'], .002)

    def test_playback_projects_sound_age_during_prediction_delay(self):
        from types import SimpleNamespace
        from dataclasses import replace
        from proactive_v1.models import Prediction, PredictionValue
        self.agent.output = MockOutputAdapter(DeliveryReceipt(DeliveryStatus.ACCEPTED))
        question = self.ask()
        self.agent.settings = replace(self.settings, require_sound_features=True)
        self.agent.ingest(SensorSnapshot(self.clock.now(), sound_rms=.002))
        self.observe(9)
        def slow_prediction(features):
            self.clock.advance(2)
            return Prediction(PredictionValue.YES, '관측 지연 테스트')
        self.agent.predictor = SimpleNamespace(predict=slow_prediction)
        self.assertFalse(self.agent.prepare_playback(question.output_id))

    def test_old_schema_and_existing_labels_survive_new_audio_logging(self):
        question = self.ask()
        self.agent.handle_permission(question.probe_id, '아니요')
        old = self.agent.logger.get(question.output_id)
        old['feature_schema_version'] = '1.0'
        old['feature_vector']['feature_schema_version'] = '1.0'
        for key in tuple(old['feature_vector']):
            if 'sound' in key:
                del old['feature_vector'][key]
        with self.store.transaction():
            self.agent.logger._update(old)
        self.restart()
        self.clock.advance(21)
        self.observe(activity_state='work', sound_rms=.002)
        for _ in range(6):
            self.observe(1, sound_rms=.002)
        newer = self.agent.tick()
        self.agent.handle_permission(newer.probe_id, '네')
        rows = self.agent.logger.export_training_data()
        self.assertEqual({row['feature_schema_version'] for row in rows}, {'1.0', '2.0'})
        legacy = next(row for row in rows if row['feature_schema_version'] == '1.0')
        self.assertEqual(legacy['permission_label'], 'NO')
        self.assertNotIn('sound_rms_now', legacy['feature_vector'])
        modern = next(row for row in rows if row['feature_schema_version'] == '2.0')
        self.assertEqual(modern['feature_vector']['sound_rms_now'], .002)
        self.assertEqual(modern['permission_label'], 'YES')

    def test_no_defers_candidate_and_old_response_cannot_accept_new_question(self):
        question = self.ask()
        self.assertEqual(self.agent.handle_permission(question.probe_id, "지금 바빠").label.value, "NO")
        self.assertEqual(self.agent.tick().action.value, "WAIT")
        self.assertEqual(len(self.output.messages), 1)
        self.clock.advance(21)
        self.ready()
        next_question = self.agent.tick()
        self.assertEqual(next_question.action.value, "ASK_PERMISSION")
        self.assertNotEqual(question.probe_id, next_question.probe_id)
        self.assertFalse(self.agent.handle_permission(question.probe_id, "네").accepted)
        self.assertEqual(self.agent.tick().action.value, "WAIT")

    def test_no_response_is_unknown_not_no_and_does_not_repeat_immediately(self):
        question = self.ask()
        self.clock.advance(9)
        self.assertEqual(self.agent.tick().action.value, "WAIT")
        record = self.agent.logger.get(question.decision_id)
        self.assertIsNone(record["permission_label"])
        self.assertEqual(record["permission_state"], "TIMED_OUT")
        self.assertEqual(len(self.output.messages), 1)

    def test_collection_timeout_retry_uses_collection_interval(self):
        self.agent.policies.set_collection(True, 30, self.agent.policies.current()['revision'])
        question = self.ask()
        self.clock.advance(9)
        self.agent.permission.expire()
        row = self.store.connection.execute('SELECT deferred_until FROM candidates WHERE candidate_id=?',
                                            (question.candidate_id,)).fetchone()
        self.assertEqual(datetime.fromisoformat(row['deferred_until']), self.clock.now()+timedelta(seconds=30))

    def test_timely_speech_allows_bounded_transcription_delay(self):
        from proactive_v1.runtime import ProactiveRuntime
        runtime = ProactiveRuntime(self.agent)
        question = self.ask()
        self.clock.advance(7)
        runtime.on_realtime_event({'type': 'input_audio_buffer.speech_started', 'item_id': 'timely-turn'})
        self.clock.advance(3)
        self.agent.permission.expire()
        result = runtime.on_realtime_event({'type': 'conversation.item.input_audio_transcription.completed',
                                            'item_id': 'timely-turn', 'transcript': '네.'})
        self.assertTrue(result['accepted'])
        self.assertEqual(result['label'], 'YES')

    def test_transcription_grace_is_bounded_and_late_speech_is_not_bound(self):
        from proactive_v1.runtime import ProactiveRuntime
        runtime = ProactiveRuntime(self.agent)
        question = self.ask()
        runtime.on_realtime_event({'type': 'input_audio_buffer.speech_started', 'item_id': 'unfinished-turn'})
        self.clock.advance(25)
        self.agent.permission.expire()
        self.assertEqual(self.agent.logger.get(question.decision_id)['permission_state'], 'TIMED_OUT')
        result = runtime.on_realtime_event({'type': 'conversation.item.input_audio_transcription.completed',
                                            'item_id': 'unfinished-turn', 'transcript': '네'})
        self.assertFalse(result['accepted'])

    def test_transcription_failure_is_logged_without_fabricating_no(self):
        from proactive_v1.runtime import ProactiveRuntime
        runtime = ProactiveRuntime(self.agent)
        question = self.ask()
        runtime.on_realtime_event({'type': 'input_audio_buffer.speech_started', 'item_id': 'failed-turn'})
        runtime.on_realtime_event({'type': 'conversation.item.input_audio_transcription.failed', 'item_id': 'failed-turn'})
        record = self.agent.logger.get(question.decision_id)
        self.assertTrue(record['transcription_failed'])
        self.assertFalse(record['transcription_pending'])
        self.assertIsNone(record['permission_label'])

    def test_late_speech_cannot_use_transcription_grace_as_extra_answer_time(self):
        from proactive_v1.runtime import ProactiveRuntime
        runtime = ProactiveRuntime(self.agent)
        question = self.ask()
        runtime.on_realtime_event({'type': 'input_audio_buffer.speech_started', 'item_id': 'timely-turn'})
        self.clock.advance(9)
        runtime.on_realtime_event({'type': 'input_audio_buffer.speech_started', 'item_id': 'late-turn'})
        self.assertIsNone(runtime.on_realtime_event({'type': 'conversation.item.input_audio_transcription.completed',
                                                    'item_id': 'late-turn', 'transcript': '네'}))
        self.assertFalse(self.agent.handle_permission(question.probe_id, '네').accepted)

    def test_ambiguous_earlier_turn_does_not_cancel_later_pending_transcription(self):
        from proactive_v1.runtime import ProactiveRuntime
        runtime = ProactiveRuntime(self.agent)
        question = self.ask()
        runtime.on_realtime_event({'type': 'input_audio_buffer.speech_started', 'item_id': 'first-turn'})
        self.clock.advance(6)
        runtime.on_realtime_event({'type': 'input_audio_buffer.speech_started', 'item_id': 'second-turn'})
        runtime.on_realtime_event({'type': 'conversation.item.input_audio_transcription.completed',
                                  'item_id': 'first-turn', 'transcript': '뭐?'})
        self.assertTrue(self.agent.logger.get(question.decision_id)['transcription_pending'])
        self.clock.advance(4)
        result = runtime.on_realtime_event({'type': 'conversation.item.input_audio_transcription.completed',
                                           'item_id': 'second-turn', 'transcript': '네'})
        self.assertEqual(result['label'], 'YES')

    def test_empty_transcription_is_failure_without_stopping_runtime(self):
        from proactive_v1.runtime import ProactiveRuntime
        runtime = ProactiveRuntime(self.agent)
        question = self.ask()
        runtime.on_realtime_event({'type': 'input_audio_buffer.speech_started', 'item_id': 'empty-turn'})
        result = runtime.on_realtime_event({'type': 'conversation.item.input_audio_transcription.completed',
                                            'item_id': 'empty-turn', 'transcript': '   '})
        self.assertEqual(result['label'], 'UNKNOWN')
        self.assertTrue(self.agent.logger.get(question.decision_id)['transcription_failed'])
        self.assertEqual(self.agent.permission.active()['state'], 'AWAITING_RESPONSE')

    def test_ambiguous_response_remains_unlabelled_until_explicit_answer(self):
        question = self.ask()
        self.assertEqual(self.agent.handle_permission(question.probe_id, "음 글쎄").label.value, "UNKNOWN")
        self.assertIsNone(self.agent.logger.get(question.decision_id)["permission_label"])
        self.assertEqual(self.agent.handle_permission(question.probe_id, "응 괜찮아").label.value, "YES")

    def test_common_spoken_yes_with_comma_is_recognized(self):
        question = self.ask()
        self.assertEqual(self.agent.handle_permission(question.probe_id, '네, 괜찮아요.').label.value, 'YES')

    def test_button_answer_is_saved_and_late_voice_cannot_overwrite_it(self):
        question = self.ask()
        feature = self.agent.logger.get(question.decision_id)['feature_vector']
        reply = self.agent.handle_permission(question.probe_id, '네', response_id='button-answer', response_method='BUTTON')
        self.assertTrue(reply.accepted)
        self.assertFalse(self.agent.handle_permission(question.probe_id, '아니요', response_id='late-voice', response_method='VOICE').accepted)
        record = self.agent.logger.get(question.decision_id)
        self.assertEqual(record['permission_label'], 'YES')
        self.assertEqual(record['permission_response_method'], 'BUTTON')
        self.assertEqual(record['feature_vector'], feature)
        self.assertEqual(self.agent.tick().action.value, 'INTERVENE')

    def test_button_cannot_answer_before_delivery_or_after_deadline(self):
        question = self.ask()
        self.clock.advance(9)
        reply = self.agent.handle_permission(question.probe_id, '아니요', response_method='BUTTON')
        self.assertFalse(reply.accepted)
        self.assertIsNone(self.agent.logger.get(question.decision_id)['permission_label'])

    def test_button_on_unplayed_question_does_not_create_a_label(self):
        self.output.receipt = DeliveryReceipt(DeliveryStatus.ACCEPTED)
        question = self.ask()
        self.assertFalse(self.agent.handle_permission(question.probe_id, 'YES', response_method='BUTTON').accepted)
        self.assertIsNone(self.agent.logger.get(question.decision_id)['permission_label'])

    def test_research_question_preserves_rule_no_and_saves_button_no(self):
        from dataclasses import replace
        self.agent = ProactiveAgent(self.memory, self.output, self.store, self.clock,
                                    replace(self.settings, require_motion_features=True, require_sound_features=True))
        self.agent.sensor_profile = {'profile_version': 'laptop-body-v3'}
        self.agent.policies.set_collection(True, 30, self.agent.policies.current()['revision'])
        for _ in range(61):
            self.observe(1, motion_score=.8, activity_state='work', sound_rms=.001)
        self.output.receipt = DeliveryReceipt(DeliveryStatus.ACCEPTED)
        question = self.agent.tick()
        self.assertEqual(question.action.value, 'ASK_PERMISSION')
        self.assertEqual(question.prediction.value.value, 'NO')
        self.assertTrue(self.agent.prepare_playback(question.output_id))
        self.agent.confirm_delivery(question.output_id, delivered=True)
        answer = self.agent.handle_permission(question.probe_id, 'NO', response_method='BUTTON')
        self.assertTrue(answer.accepted)
        record = self.agent.logger.get(question.decision_id)
        self.assertEqual(record['sampling_prediction'], 'YES')
        self.assertEqual(record['interruptibility_prediction'], 'NO')
        self.assertEqual(record['permission_label'], 'NO')
        self.assertEqual(record['motion_band'], 'high')
        self.assertEqual(self.agent.tick().action.value, 'WAIT')
        self.assertEqual(len(self.output.messages), 1)
        exported = self.agent.logger.export_training_data()[0]
        self.assertEqual(exported['permission_response_method'], 'BUTTON')

    def test_gui_button_saves_current_question_and_disables_duplicate_submission(self):
        import time
        from proactive_v1.dashboard import ProactiveDashboard
        from proactive_v1.models import jsonable
        # Tk 시간과 가상 Clock을 맞추되 센서 6초 관측은 실제로 기다리지 않는다.
        self.clock._now = datetime.now(timezone.utc)-timedelta(seconds=6)
        # 후보 날짜도 같은 시계에 맞춘다. 고정 NOW의 '내일'은 실제 실행일에 만료된다.
        self.memory.facts[0]['created_at'] = self.clock.now().isoformat()
        # 새벽에는 '내일 9시'의 하루 전 알림 시각이 아직 미래다. GUI 검사는
        # 실행 시각과 무관하게 이미 알림 가능한 명시적 일정을 사용한다.
        self.memory.facts[0]['event_time'] = (self.clock.now()+timedelta(hours=1)).isoformat()
        question = self.ask()
        def answer(identity, label, at):
            self.clock.advance(max(0, (at-self.clock.now()).total_seconds()))
            return jsonable(self.agent.handle_permission(identity, label, responded_at=at,
                response_id='gui-click', response_method='BUTTON'))
        try:
            dashboard = ProactiveDashboard(self.path, live=True, on_permission=answer)
        except RuntimeError:
            self.skipTest('Tk 데스크톱을 사용할 수 없습니다.')
        def pump(predicate):
            until = time.monotonic()+4
            while not predicate() and time.monotonic()<until:
                dashboard.window.update()
                time.sleep(.01)
            self.assertTrue(predicate())
        try:
            pump(lambda: str(dashboard.answer_yes.cget('state')) == 'normal')
            dashboard.answer_yes.invoke()
            self.assertEqual(str(dashboard.answer_no.cget('state')), 'disabled')
            pump(lambda: '저장 완료' in dashboard.answer_result.cget('text'))
            row = self.agent.logger.get(question.decision_id)
            self.assertEqual(row['permission_label'], 'YES')
            self.assertEqual(row['permission_response_method'], 'BUTTON')
            self.assertEqual(str(dashboard.answer_yes.cget('state')), 'disabled')
        finally:
            dashboard.close()

    def test_uncertain_question_and_mixed_answer_are_not_guessed_as_yes(self):
        question = self.ask()
        for answer in ('네?', '뭐?', '네, 지금은 말하면 안 돼요'):
            self.assertEqual(self.agent.handle_permission(question.probe_id, answer).label.value, 'UNKNOWN')

    def test_content_rejection_is_not_timing_no(self):
        question = self.ask()
        self.agent.handle_permission(question.probe_id, "그 알림은 필요 없어")
        self.assertIsNone(self.agent.logger.get(question.decision_id)["permission_label"])
        self.assertEqual(self.agent.queue.get(question.candidate_id).status, CandidateStatus.CANCELLED)
        self.assertEqual(self.agent.tick().action.value, "IGNORE")

    def test_grant_does_not_override_absence_or_current_speech(self):
        question = self.ask()
        self.agent.handle_permission(question.probe_id, "네")
        self.observe(1, speech_activity=True)
        self.assertEqual(self.agent.tick().action.value, "WAIT")
        self.observe(1, person_count=0, speech_activity=False)
        self.assertEqual(self.agent.tick().action.value, "WAIT")
        self.observe(1)
        self.assertEqual(self.agent.tick().action.value, "INTERVENE")

    def test_expired_grant_and_late_response_do_not_deliver(self):
        question = self.ask()
        self.clock.advance(9)
        self.assertFalse(self.agent.handle_permission(question.probe_id, "네").accepted)
        self.assertEqual(len(self.output.messages), 1)
        self.clock.advance(20)
        second = self.ask()
        self.agent.handle_permission(second.probe_id, "네")
        self.clock.advance(11)
        self.observe()
        self.assertEqual(self.agent.tick().action.value, "WAIT")
        self.assertEqual(len(self.output.messages), 2)

    def test_feature_before_question_is_frozen_and_labels_are_separate(self):
        question = self.ask()
        before = self.agent.logger.get(question.decision_id)["feature_vector"]
        self.observe(1, speech_activity=True, motion_score=0.8)
        self.agent.handle_permission(question.probe_id, "네")
        self.observe(1)
        notification = self.agent.tick()
        self.agent.record_feedback(notification.decision_id, "내용은 유용하지만 방해됨", timing_label="NO", helpfulness_label="YES")
        record = self.agent.logger.get(question.decision_id)
        self.assertEqual(record["feature_vector"], before)
        self.assertEqual(record["permission_label"], "YES")
        self.assertIsNone(record["timing_label"])
        rows = self.agent.logger.export_training_data()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["label"], "YES")
        self.assertEqual(rows[0]["feature_vector"], before)
        timing = self.agent.logger.export_training_data(target="timing")
        self.assertEqual(timing[0]["label"], "NO")

    def test_accepted_question_requires_actual_delivery_ack(self):
        self.output.receipt = DeliveryReceipt(DeliveryStatus.ACCEPTED)
        question = self.ask()
        self.assertFalse(self.agent.handle_permission(question.probe_id, "네").accepted)
        self.assertEqual(self.agent.tick().action.value, "WAIT")
        self.agent.confirm_delivery(question.output_id, delivered=True)
        self.assertTrue(self.agent.handle_permission(question.probe_id, "네").accepted)
        notification = self.agent.tick()
        self.assertEqual(notification.delivery_status, DeliveryStatus.ACCEPTED)
        self.assertEqual(self.agent.queue.get(question.candidate_id).status, CandidateStatus.PENDING)
        self.agent.confirm_delivery(notification.output_id, delivered=True)
        self.assertEqual(self.agent.queue.get(question.candidate_id).status, CandidateStatus.DELIVERED)

    def test_playback_gate_refreshes_features_and_prevents_stale_question(self):
        self.output.receipt = DeliveryReceipt(DeliveryStatus.ACCEPTED)
        question = self.ask()
        self.observe(1, speech_activity=True)
        self.assertFalse(self.agent.prepare_playback(question.output_id))
        self.assertFalse(self.agent.handle_permission(question.probe_id, "네").accepted)

    def test_restart_does_not_replay_question_or_reuse_old_grant(self):
        question = self.ask()
        self.agent.handle_permission(question.probe_id, "네")
        self.restart()
        self.ready()
        self.assertEqual(self.agent.tick().action.value, "WAIT")
        self.assertEqual(len(self.output.messages), 1)
        self.assertFalse(self.agent.handle_permission(question.probe_id, "네").accepted)

    def test_unknown_output_and_process_stop_do_not_auto_resend(self):
        def stops(message):
            raise SystemExit("합성 종료")

        self.agent.output = CallbackOutputAdapter(stops)
        self.ready()
        with self.assertRaises(SystemExit):
            self.agent.tick()
        self.restart()
        self.ready()
        self.assertEqual(self.agent.tick().action.value, "WAIT")
        self.assertEqual(self.output.messages, [])

    def test_notification_failure_does_not_replay_without_new_permission(self):
        question = self.ask()
        self.agent.handle_permission(question.probe_id, "네")
        self.output.receipt = DeliveryReceipt(DeliveryStatus.FAILED)
        result = self.agent.tick()
        self.assertEqual(result.delivery_status, DeliveryStatus.FAILED)
        self.observe(4)
        self.assertEqual(self.agent.tick().action.value, "WAIT")
        self.assertEqual(len(self.output.messages), 2)

    def test_completion_requires_explicit_completion_words(self):
        question = self.ask()
        self.assertFalse(self.agent.handle_completion(question.candidate_id, "네"))
        self.agent.handle_permission(question.probe_id, "네")
        self.agent.tick()
        self.assertTrue(self.agent.handle_completion(question.candidate_id, "그거 이미 끝냈어."))
        self.assertEqual(self.memory.facts[0]["status"], "completed")
        self.assertEqual(self.agent.tick().action.value, "IGNORE")

    def test_no_memory_and_missing_sensor_never_ask(self):
        self.assertEqual(self.agent.tick().prediction.value.value, "UNKNOWN")
        self.assertEqual(self.agent.tick().action.value, "WAIT")
        self.memory.facts.clear()
        other_store = SQLiteStore()
        try:
            other = ProactiveAgent(self.memory, self.output, other_store, self.clock, self.settings)
            self.assertEqual(other.tick().action.value, "IGNORE")
        finally:
            other_store.close()
        self.assertEqual(self.output.messages, [])

    def test_memory_update_cancels_grant_before_notification(self):
        question = self.ask()
        self.agent.handle_permission(question.probe_id, "네")
        self.memory.facts[0]["scope"] = "blocked"
        self.agent.refresh_candidates(force=True)
        self.assertEqual(self.agent.tick().action.value, "IGNORE")
        self.assertEqual(len(self.output.messages), 1)

    def test_same_response_event_cannot_authorize_two_questions(self):
        question = self.ask()
        self.agent.handle_permission(question.probe_id, "아니요", response_id="same-user-turn")
        self.clock.advance(21)
        second = self.ask()
        self.assertFalse(self.agent.handle_permission(second.probe_id, "네", response_id="same-user-turn").accepted)

    def test_fast_delivery_ack_does_not_get_downgraded(self):
        def callback(message):
            self.agent.confirm_delivery(message.output_id, delivered=True)
            return DeliveryReceipt(DeliveryStatus.ACCEPTED)

        self.agent.output = CallbackOutputAdapter(callback)
        question = self.ask()
        self.assertEqual(question.delivery_status, DeliveryStatus.DELIVERED)
        self.assertTrue(self.agent.handle_permission(question.probe_id, "네").accepted)

    def test_metrics_do_not_claim_prediction_accuracy(self):
        question = self.ask()
        self.agent.handle_permission(question.probe_id, "아니요")
        metrics = self.agent.logger.metrics()
        self.assertEqual(metrics["permission_yes"], 0)
        self.assertEqual(metrics["permission_no"], 1)
        self.assertEqual(metrics["permission_acceptance_rate"], 0)
        self.assertNotIn("accuracy", metrics)
        target = Path(self.directory.name) / "dataset.jsonl"
        self.agent.logger.export_training_data(target)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["label"], "NO")

    def test_realtime_output_has_ids_and_does_not_disclose_content_in_question(self):
        from proactive_v1.output import RealtimeOutputAdapter
        events = []
        self.agent.output = RealtimeOutputAdapter(events.append, lambda: True)
        question = self.ask()
        event = events[0]
        self.assertEqual(event["type"], "response.create")
        self.assertEqual(event["response"]["metadata"]["proactive_output_id"], question.output_id)
        self.assertEqual(event["response"]["conversation"], "none")
        self.assertEqual(event["response"]["input"], [])
        self.assertNotIn("발표", event["response"]["instructions"])

    def test_runtime_routes_sensors_response_and_delivery_by_explicit_id(self):
        from proactive_v1.runtime import ProactiveRuntime
        runtime = ProactiveRuntime(self.agent)
        question = self.ask()
        result = runtime.handle_event({"type": "permission", "probe_id": question.probe_id,
                                       "text": "네", "response_id": "user-turn"})
        self.assertEqual(result["label"], "YES")
        self.assertEqual(runtime.handle_event({"type": "tick"})["action"], "INTERVENE")
        with self.assertRaises(ValueError):
            runtime.handle_event({"type": "delivery", "output_id": question.output_id, "delivered": "false"})

    def test_realtime_late_transcription_stays_bound_to_original_probe(self):
        from proactive_v1.runtime import ProactiveRuntime
        runtime = ProactiveRuntime(self.agent)
        question = self.ask()
        runtime.on_realtime_event({"type": "input_audio_buffer.speech_started", "item_id": "old-turn"})
        self.agent.handle_permission(question.probe_id, "아니요")
        self.clock.advance(21)
        next_question = self.ask()
        runtime.on_realtime_event({"type": "conversation.item.input_audio_transcription.completed",
                                   "item_id": "old-turn", "transcript": "네"})
        self.assertEqual(self.agent.logger.get(next_question.decision_id)["permission_state"], "AWAITING_RESPONSE")

    def test_settings_json_is_editable_and_unknown_keys_fail(self):
        settings_file = Path(self.directory.name) / "settings.json"
        settings_file.write_text('{"quiet_seconds": 2, "rest_states": ["rest"]}', encoding="utf-8")
        self.assertEqual(Settings.from_json(settings_file).quiet_seconds, 2)
        settings_file.write_text('{"quite_seconds": 2}', encoding="utf-8")
        with self.assertRaises(ValueError):
            Settings.from_json(settings_file)

    def test_partial_sensor_failure_and_bounded_context_do_not_invent_availability(self):
        self.observe()
        self.assertFalse(self.agent.ingest({"timestamp": NOW.isoformat(), "speech_activity": "false"}))
        self.clock.advance(11)
        self.agent.ingest(SensorSnapshot(self.clock.now(), speech_activity=False))
        self.assertEqual(self.agent.tick().prediction.value.value, "UNKNOWN")
        for _ in range(1800):
            self.observe(1, motion_score=0.25)
        features = self.agent.extractor.extract(self.agent.context)
        self.assertEqual(features.mean_motion_60s, 0.25)
        self.assertEqual(features.speech_ratio_60s, 0)
        self.assertLessEqual(len(self.agent.context.history()), 121)
        self.clock.advance(121)
        self.assertEqual(self.agent.context.history(), ())

    def test_duplicate_memory_completion_uses_current_source(self):
        self.memory.facts[0].update(content="발표 자료 미완료")
        self.agent.refresh_candidates(force=True)
        self.memory.facts.append({"memory_id": "m2", "memory_type": "task", "content": "발표 자료 미완료", "importance": 5})
        self.agent.refresh_candidates(force=True)
        self.memory.facts[0].update(content="논문 미완료", importance=1)
        self.agent.refresh_candidates(force=True)
        question = self.ask()
        self.assertEqual(self.agent.queue.get(question.candidate_id).source_memory_id, "m2")
        self.agent.handle_permission(question.probe_id, "네")
        self.agent.tick()
        self.agent.handle_completion(question.candidate_id, "그거 이미 끝냈어.")
        self.assertEqual(self.memory.facts[1]["status"], "completed")
        self.assertNotEqual(self.memory.facts[0].get("status"), "completed")

    def test_concurrent_ticks_reserve_only_one_question(self):
        from concurrent.futures import ThreadPoolExecutor
        second_store = SQLiteStore(self.path)
        try:
            second = ProactiveAgent(self.memory, self.output, second_store, self.clock, self.settings)
            self.ready()
            for snapshot in self.agent.context.history():
                second.ingest(snapshot)
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(lambda agent: agent.tick(), [self.agent, second]))
            self.assertEqual(sum(result.action.value == "ASK_PERMISSION" for result in results), 1)
            self.assertEqual(len(self.output.messages), 1)
        finally:
            second_store.close()

    def test_output_adapter_can_receive_ack_from_other_thread_without_deadlock(self):
        import threading
        workers = []

        def callback(message):
            done = threading.Event()

            def acknowledge():
                self.agent.confirm_delivery(message.output_id, delivered=True)
                done.set()

            worker = threading.Thread(target=acknowledge)
            workers.append(worker)
            worker.start()
            if not done.wait(1):
                raise TimeoutError("출력 중 Agent lock이 ACK를 막았습니다.")
            return DeliveryReceipt(DeliveryStatus.ACCEPTED)

        self.agent.output = CallbackOutputAdapter(callback)
        try:
            question = self.ask()
            self.assertEqual(question.delivery_status, DeliveryStatus.DELIVERED)
        finally:
            for worker in workers:
                worker.join(timeout=2)

    def test_unclear_response_turn_cannot_be_reused_for_later_permission(self):
        question = self.ask()
        self.agent.handle_permission(question.probe_id, "글쎄", response_id="unclear-turn")
        self.clock.advance(9)
        self.agent.tick()
        self.clock.advance(16)
        next_question = self.ask()
        self.assertFalse(self.agent.handle_permission(next_question.probe_id, "네", response_id="unclear-turn").accepted)

    def test_completion_does_not_propagate_to_inactive_historical_source(self):
        self.memory.facts[0].update(content="보고서 미완료")
        self.memory.facts.append({"memory_id": "m2", "memory_type": "task", "content": "보고서 미완료"})
        self.agent.refresh_candidates(force=True)
        original = self.agent.queue.ready(self.clock.now())[0]
        self.memory.facts[0].update(content="논문 미완료")
        self.agent.refresh_candidates(force=True)
        self.memory.facts[0]["status"] = "completed"
        self.agent.refresh_candidates(force=True)
        self.assertEqual(self.agent.queue.get(original.candidate_id).status, CandidateStatus.PENDING)

    def test_attaching_second_controller_does_not_cancel_live_question(self):
        question = self.ask()
        second_store = SQLiteStore(self.path)
        try:
            ProactiveAgent(self.memory, self.output, second_store, self.clock, self.settings)
            self.assertTrue(self.agent.handle_permission(question.probe_id, "네").accepted)
        finally:
            second_store.close()

    def test_playback_preparation_cannot_overwrite_concurrent_ack_and_yes(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        second_store = SQLiteStore(self.path)
        try:
            second = ProactiveAgent(self.memory, self.output, second_store, self.clock, self.settings)
            self.output.receipt = DeliveryReceipt(DeliveryStatus.ACCEPTED)
            question = self.ask()
            entered, release = threading.Event(), threading.Event()
            original = self.agent.predictor.predict

            def pause(features):
                entered.set()
                release.wait(2)
                return original(features)

            self.agent.predictor.predict = pause
            with ThreadPoolExecutor(max_workers=1) as executor:
                preparation = executor.submit(self.agent.prepare_playback, question.output_id)
                self.assertTrue(entered.wait(1))
                second.confirm_delivery(question.output_id, delivered=True)
                second.handle_permission(question.probe_id, "네")
                release.set()
                self.assertFalse(preparation.result(timeout=2))
            record = self.agent.logger.get(question.decision_id)
            self.assertEqual(record["delivery_status"], "DELIVERED")
            self.assertEqual(record["permission_label"], "YES")
        finally:
            second_store.close()

    def test_concurrent_playback_start_is_reserved_once(self):
        from concurrent.futures import ThreadPoolExecutor
        second_store = SQLiteStore(self.path)
        try:
            second = ProactiveAgent(self.memory, self.output, second_store, self.clock, self.settings)
            self.output.receipt = DeliveryReceipt(DeliveryStatus.ACCEPTED)
            question = self.ask()
            for snapshot in self.agent.context.history():
                second.ingest(snapshot)
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(lambda agent: agent.prepare_playback(question.output_id), [self.agent, second]))
            self.assertEqual(sum(results), 1)
        finally:
            second_store.close()

    def test_sensor_ttl_includes_prediction_and_database_wait_before_playback(self):
        from dataclasses import replace
        settings = replace(self.settings, permission_grant_seconds=30)
        self.agent = ProactiveAgent(self.memory, self.output, self.store, self.clock, settings)
        self.output.receipt = DeliveryReceipt(DeliveryStatus.ACCEPTED)
        question = self.ask()
        self.agent.confirm_delivery(question.output_id, delivered=True)
        self.agent.handle_permission(question.probe_id, "네")
        notification = self.agent.tick()
        self.clock.advance(9)
        original = self.agent.predictor.predict

        def slow_prediction(features):
            self.clock.advance(2)
            return original(features)

        self.agent.predictor.predict = slow_prediction
        self.assertFalse(self.agent.prepare_playback(notification.output_id))
        self.assertFalse(self.agent.logger.get(notification.output_id)["intervention_executed"])

    def test_single_command_demo_uses_final_permission_pipeline(self):
        import os
        import subprocess
        import sys
        result = subprocess.run([sys.executable, "-m", "proactive_v1", "--demo"],
            cwd=ROOT.parent, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8"),
            capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["permission_labels"], ["NO", "YES"])
        self.assertEqual(report["actions"], ["WAIT", "ASK_PERMISSION", "WAIT", "ASK_PERMISSION", "INTERVENE", "IGNORE"])

    def test_jsonl_process_requires_question_and_notification_delivery_ack(self):
        import os
        import queue
        import subprocess
        import sys
        import threading
        facts_file = Path(self.directory.name) / "facts.json"
        settings_file = Path(self.directory.name) / "settings.json"
        facts_file.write_text(json.dumps([{"memory_id": "cli-task", "memory_type": "task", "content": "발표 미완료"}], ensure_ascii=False), encoding="utf-8")
        settings_file.write_text('{"quiet_seconds": 0.5}', encoding="utf-8")
        process = subprocess.Popen([sys.executable, "-m", "proactive_v1", "--memory-file", str(facts_file),
            "--settings", str(settings_file), "--db", str(Path(self.directory.name) / "cli.sqlite3")],
            cwd=ROOT.parent, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8"),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        incoming = queue.Queue()
        reader = threading.Thread(target=lambda: [incoming.put(json.loads(line)) for line in process.stdout], daemon=True)
        reader.start()

        def send(event):
            process.stdin.write(json.dumps(event, ensure_ascii=False) + "\n")
            process.stdin.flush()

        def receive(predicate):
            import time
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                event = incoming.get(timeout=max(0.01, deadline - time.monotonic()))
                if predicate(event):
                    return event
            self.fail("JSONL 프로세스가 필요한 이벤트를 반환하지 않았습니다.")

        try:
            now = datetime.now(timezone.utc)
            for age, activity in ((2, "work"), (1, "break")):
                send({"type": "sensor", "snapshot": {"timestamp": (now - timedelta(seconds=age)).isoformat(),
                    "person_count": 1, "speech_activity": False, "activity_state": activity}})
            send({"type": "tick"})
            question = receive(lambda event: event.get("type") == "output_request" and event["kind"] == "PERMISSION")
            send({"type": "playback_start", "output_id": question["output_id"]})
            self.assertTrue(receive(lambda event: "allowed" in event)["allowed"])
            send({"type": "delivery", "output_id": question["output_id"], "delivered": True})
            send({"type": "permission", "probe_id": question["probe_id"], "text": "네", "response_id": "cli-turn"})
            self.assertEqual(receive(lambda event: "label" in event)["label"], "YES")
            send({"type": "tick"})
            notification = receive(lambda event: event.get("type") == "output_request" and event["kind"] == "NOTIFICATION")
            send({"type": "playback_start", "output_id": notification["output_id"]})
            self.assertTrue(receive(lambda event: "allowed" in event)["allowed"])
            send({"type": "delivery", "output_id": notification["output_id"], "delivered": True})
            send({"type": "metrics"})
            self.assertEqual(receive(lambda event: "notifications_delivered" in event)["notifications_delivered"], 1)
            process.stdin.close()
            process.wait(timeout=5)
            reader.join(timeout=1)
            self.assertEqual(process.returncode, 0, process.stderr.read())
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()


if __name__ == "__main__":
    unittest.main()
