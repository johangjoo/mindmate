from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
import json

import pytest

from proactive_v1.clock import FakeClock
from proactive_v1.memory import MockMemoryAdapter
from proactive_v1.models import DeliveryReceipt,DeliveryStatus,SensorSnapshot
from proactive_v1.output import CallbackOutputAdapter
from proactive_v1.storage import SQLiteStore

NOW=datetime(2026,10,27,3,tzinfo=timezone.utc)
RAW=json.dumps(dict(past='folding clothes',now='hands off clothes, supported back',intent='TAKING_BREAK',
                    decision='ASK_PERMISSION',reason='clothes released; supported rest'))


def bridge(**options):
    from proactive_v2.visual_intent_bridge import VisualIntentBridge,IntentBridgeSettings
    settings=options.pop('settings',IntentBridgeSettings(enabled=True))
    item=VisualIntentBridge(settings,session=SimpleNamespace(is_connected=True,is_session_configured=True,is_responding=False),
        memory=MockMemoryAdapter(options.pop('facts',[dict(memory_id='test-task',memory_type='task',content='발표 준비 미완료',created_at=NOW.isoformat())])),
        output=CallbackOutputAdapter(lambda m:DeliveryReceipt(DeliveryStatus.ACCEPTED)),store=SQLiteStore(),clock=FakeClock(NOW))
    item.accept(RAW,NOW,{'source':'synthetic_test'})
    item.ingest(SensorSnapshot(NOW,person_count=1,camera_available=True,speech_activity=False,audio_available=True,sound_rms=.001))
    return item


def test_one_vlm_ask_reaches_permission_yes_notification_and_ack_without_rest_votes():
    item=bridge();ask=item.agent.tick()
    assert ask.action.value=='ASK_PERMISSION'
    assert item.agent.prepare_playback(ask.output_id)
    assert item.agent.logger.get(ask.output_id)['delivery_status']=='ACCEPTED'
    item.agent.confirm_delivery(ask.output_id,delivered=True)
    assert item.agent.handle_permission(ask.probe_id,'응',response_id='yes').accepted
    notice=item.agent.tick();assert notice.action.value=='INTERVENE'
    assert item.agent.prepare_playback(notice.output_id)
    item.agent.confirm_delivery(notice.output_id,delivered=True)
    assert item.agent.tick().action.value=='IGNORE'
    assert item.store.connection.execute('SELECT count(*) FROM visual_intent_observations').fetchone()[0]==1


def test_no_and_unanswered_do_not_notify():
    for answer in ('아니',None):
        item=bridge();ask=item.agent.tick()
        item.agent.prepare_playback(ask.output_id);item.agent.confirm_delivery(ask.output_id,delivered=True)
        if answer:item.agent.handle_permission(ask.probe_id,answer,response_id='no')
        else:item.clock.advance(31)
        assert item.agent.tick().action.value=='WAIT'


def test_raw_wait_and_validation_issue_never_become_vlm_ask():
    item=bridge()
    p=json.loads(RAW);p['decision']='WAIT';item.clock.advance(.1)
    item.accept(json.dumps(p),item.clock.now(),{})
    assert item.agent.tick().action.value=='WAIT'
    item.clock.advance(.1);p.update(intent='CONTINUING_ACTIVITY',decision='ASK_PERMISSION')
    item.accept(json.dumps(p),item.clock.now(),{})
    assert item.latest()['decision']=='ASK_PERMISSION'
    assert item.agent.tick().action.value=='WAIT'  # held by consistency gate, not scored as VLM WAIT


def test_ending_activity_without_established_rest_cannot_ask():
    item=bridge();item.clock.advance(.1)
    value=json.loads(RAW);value.update(intent='ENDING_ACTIVITY',decision='ASK_PERMISSION')
    item.accept(json.dumps(value),item.clock.now(),{})
    assert item.latest()['decision']=='ASK_PERMISSION'  # 원문은 진단용으로 보존한다.
    assert item.agent.tick().action.value=='WAIT'


def test_task_conversation_dnd_stale_disabled_and_playback_rechecks():
    from proactive_v2.visual_intent_bridge import IntentBridgeSettings
    assert bridge(facts=[]).agent.tick().action.value=='IGNORE'
    assert bridge(settings=IntentBridgeSettings()).agent.tick().action.value=='WAIT'
    assert bridge(settings=IntentBridgeSettings(enabled=True,dnd_start='11:00',dnd_end='13:00')).agent.tick().action.value=='WAIT'
    item=bridge();ask=item.agent.tick();item.session.is_responding=True
    assert not item.agent.prepare_playback(ask.output_id)
    item=bridge();item.clock.advance(11)
    assert item.agent.tick().action.value=='WAIT'
    item=bridge();item.note_user_activity();assert item.agent.tick().action.value=='WAIT'


def test_invalid_new_observation_clears_previous_ask_but_out_of_order_does_not():
    item=bridge()
    assert not item.accept('{}',NOW-timedelta(seconds=1),{})
    assert item.latest()['decision']=='ASK_PERMISSION'
    item.clock.advance(.1)
    assert not item.accept('{}',item.clock.now(),{})
    assert item.latest() is None and item.agent.tick().action.value=='WAIT'


def test_shared_sensors_only_and_work_label_does_not_override_vlm():
    item=bridge()
    item.ingest(SensorSnapshot(NOW,person_count=1,camera_available=True,speech_activity=False,audio_available=True,
                              sound_rms=.001,activity_state='work'))
    assert item.agent.tick().action.value=='ASK_PERMISSION'
    for changes in (dict(person_count=2),dict(speech_activity=True),dict(camera_available=False)):
        blocked=bridge();blocked.clock.advance(.1)
        blocked.ingest(SensorSnapshot(blocked.clock.now(),**changes))
        assert blocked.agent.tick().action.value=='WAIT'


def test_loud_non_speech_sound_does_not_block_unless_rms_gate_enabled():
    from proactive_v2.visual_intent_bridge import IntentBridgeSettings
    # 타이핑/생활 소음: RMS는 크지만 서버 VAD는 발화가 아니라고 판단한 상태.
    noisy=dict(person_count=1,camera_available=True,audio_available=True,speech_activity=False,sound_rms=.2)
    item=bridge();item.clock.advance(.1);item.ingest(SensorSnapshot(item.clock.now(),**noisy))
    assert item.agent.tick().action.value=='ASK_PERMISSION'
    legacy=bridge(settings=IntentBridgeSettings(enabled=True,block_on_sound_rms=True))
    legacy.clock.advance(.1);legacy.ingest(SensorSnapshot(legacy.clock.now(),**noisy))
    assert legacy.agent.tick().action.value=='WAIT'
    # 같은 소음이라도 서버 VAD가 발화 중이면 보류한다.
    talking=bridge();talking.clock.advance(.1);talking.ingest(SensorSnapshot(talking.clock.now(),**dict(noisy,speech_activity=True)))
    assert talking.agent.tick().action.value=='WAIT'


def test_observation_age_limit_is_configurable_and_bounded():
    from proactive_v2.visual_intent_bridge import IntentBridgeSettings
    item=bridge(settings=IntentBridgeSettings(enabled=True,observation_max_age_seconds=20.0))
    item.clock.advance(15)
    item.ingest(SensorSnapshot(item.clock.now(),person_count=1,camera_available=True,audio_available=True,speech_activity=False,sound_rms=.001))
    assert item.block_reason() is None  # 10초는 넘었지만 20초 이내
    item.clock.advance(6);assert item.block_reason()=='의도 관측 만료'
    with pytest.raises(ValueError):IntentBridgeSettings(observation_max_age_seconds=61)
    with pytest.raises(ValueError):IntentBridgeSettings(speech_end_hold_seconds=-1)


def test_vad_speech_end_hold_is_short_but_conversation_hold_is_kept():
    item=bridge();item.note_user_activity(3.0)
    assert item.block_reason()=='일반 대화 뒤 대기'
    item.clock.advance(3.1);assert item.block_reason() is None
    item.note_user_activity();item.note_user_activity(3.0)  # 짧은 VAD 보류가 긴 대화 보류를 줄이지 않는다.
    item.clock.advance(10);assert item.block_reason()=='일반 대화 뒤 대기'


def test_concurrent_invalidation_between_gate_and_snapshot_does_not_raise():
    item=bridge();item.latest=lambda:None
    prediction=item.agent.predictor.predict(item.agent.extractor.extract(item.agent.context))
    assert prediction.value.value=='UNKNOWN'


def test_future_observation_does_not_poison_later_current_observations():
    item=bridge()
    assert not item.accept(RAW,NOW+timedelta(days=1),{})
    item.clock.advance(1)
    assert item.accept(RAW,item.clock.now(),{})
    assert item.latest()['decision']=='ASK_PERMISSION'
