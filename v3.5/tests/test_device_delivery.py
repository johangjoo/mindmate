"""V3.5 점수 판정에서 음성 요청·재생 재검사·영속 중복 방지까지 확인한다."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


BUNDLE = Path(__file__).resolve().parents[1]


def check_device_delivery() -> None:
    from proactive_v1.clock import FakeClock
    from proactive_v1.future_tasks import FutureTaskMemory
    from proactive_v1.models import SensorSnapshot
    from proactive_v1.output import RealtimeOutputAdapter
    from proactive_v1.storage import SQLiteStore
    from proactive_v1.task_notifications import configure_task_notifications
    from proactive_v2.task_urgency import TimeUrgencyTaskPolicy
    from proactive_v2.visual_intent_bridge import IntentBridgeSettings, VisualIntentBridge

    clock = FakeClock(datetime(2026, 1, 24, 6, tzinfo=timezone.utc))
    task = dict(
        task_id=1, user_id='test', title='테스트 일정', due_date='2026-01-24',
        due_time='15:00:00', timezone='Asia/Seoul', scheduled_at='2026-01-24T15:00:00+09:00',
        time_precision='minute', needs_clarification=False, status='pending')
    helper = Mock()
    helper.list_future_tasks.return_value = [task]
    sent = []

    def connect(store: SQLiteStore) -> VisualIntentBridge:
        memory = FutureTaskMemory('test', helper, clock)
        bridge = VisualIntentBridge(IntentBridgeSettings(enabled=True, decision_policy='score_v3_5'),
            session=SimpleNamespace(is_connected=True, is_session_configured=True, is_responding=False),
            memory=memory, store=store, clock=clock, output=RealtimeOutputAdapter(sent.append, lambda: True))
        configure_task_notifications(bridge.agent)
        bridge.agent.companion = TimeUrgencyTaskPolicy(bridge.agent.companion.preferences, memory, clock)
        return bridge

    def observe(bridge: VisualIntentBridge, attention: str, action: str) -> None:
        clock.advance(1)
        now = clock.now()
        raw = dict(past=action, now=action, intent='CONTINUING_ACTIVITY', attention=attention,
                   decision='ASK_PERMISSION' if attention == 'CASUAL' else 'WAIT', reason=action, score=.8)
        assert bridge.accept(json.dumps(raw), now, {})
        bridge.ingest(SensorSnapshot(now, person_count=1, camera_available=True,
                                     audio_available=True, speech_activity=False, sound_rms=.001))

    with TemporaryDirectory() as directory:
        db = Path(directory) / 'test.sqlite3'
        with closing(SQLiteStore(db)) as store:
            bridge = connect(store)
            observe(bridge, 'FOCUSED', 'writing lecture notes')
            assert bridge.agent.tick().action.value == 'WAIT' and not sent
            observe(bridge, 'CASUAL', 'playing video game')
            output = bridge.agent.tick()
            assert output.action.value == 'INTERVENE'
            assert sent[0]['response']['metadata']['proactive_output_id'] == output.output_id
            assert bridge.agent.prepare_playback(output.output_id)
            bridge.agent.confirm_delivery(output.output_id, delivered=True)

        clock.advance(3600)
        with closing(SQLiteStore(db)) as store:
            restarted = connect(store)
            observe(restarted, 'CASUAL', 'playing video game')
            assert restarted.agent.tick().action.value == 'WAIT'
            assert len(sent) == 1
            assert restarted.agent.logger.get(output.output_id)['delivery_status'] == 'DELIVERED'

            # 새 일정은 전달 가능하지만, 예약 뒤 집중 장면으로 바뀌면 재생 직전에 보류한다.
            helper.list_future_tasks.return_value = [task, dict(task, task_id=2)]
            restarted.agent.refresh_candidates(force=True)
            next_output = restarted.agent.tick()
            assert next_output.action.value == 'INTERVENE'
            observe(restarted, 'FOCUSED', 'writing lecture notes')
            assert not restarted.agent.prepare_playback(next_output.output_id)


class DeviceDeliveryTests(unittest.TestCase):
    def test_bundled_score_to_delivery(self):
        result = subprocess.run([sys.executable, '-I', '-S', '-B', str(Path(__file__).resolve())],
                                capture_output=True, encoding='utf-8', errors='replace', timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    sys.path.insert(0, str(BUNDLE))
    check_device_delivery()
