from dataclasses import replace
from datetime import timedelta

import pytest

from proactive_v1.companion import CompanionPolicy, Preferences
from proactive_v1.models import DeliveryStatus
from proactive_v1.storage import SQLiteStore
from proactive_v2.tests.test_visual_intent_live import service, ready, tmp_path


def direct(tmp_path, level='medium'):
    s = service(tmp_path)
    s.agent.companion = CompanionPolicy(Preferences(s.store, 'test'), s.clock)
    s.agent.companion.preferences.update(proactive_level=level)
    ready(s)
    return s


def test_preferences_persist_isolate_validate(tmp_path):
    db = tmp_path / 'preferences.sqlite3'
    store = SQLiteStore(db)
    first = Preferences(store, 'first')
    assert first.get()['proactive_level'] == 'medium'
    first.update(proactive_level='high', proactive_enabled=False)
    assert Preferences(store, 'second').get()['proactive_enabled'] is True
    for value in ('off', 'HIGH', '', None, 2):
        with pytest.raises(ValueError):
            first.update(proactive_level=value)
    with pytest.raises(ValueError):
        first.update(proactive_enabled=1)
    store.close()
    store = SQLiteStore(db)
    assert Preferences(store, 'first').get()['proactive_enabled'] is False
    assert Preferences(store, 'first').get()['proactive_level'] == 'high'
    store.close()


@pytest.mark.parametrize('level,expected', [('low', 'WAIT'), ('medium', 'INTERVENE'), ('high', 'INTERVENE')])
def test_levels_and_no_permission_probe(tmp_path, level, expected):
    s = direct(tmp_path, level)
    result = s.agent.tick()
    assert result.action.value == expected
    assert s.agent.permission.active() is None
    if expected == 'INTERVENE':
        record = s.agent.logger.get(result.output_id)
        assert record['output_kind'] == 'DIRECT'
        assert record['permission_label'] is None
        assert '지금 잠깐' not in str(s.voice.send_event.call_args)
    s.close()


@pytest.mark.parametrize('change', [{'proactive_level': 'low'}, {'proactive_enabled': False}])
def test_queued_output_rechecks_settings(tmp_path, change):
    s = direct(tmp_path, 'high')
    result = s.agent.tick()
    s.agent.companion.preferences.update(**change)
    assert not s.agent.prepare_playback(result.output_id)
    assert s.agent.logger.get(result.output_id)['delivery_status'] == 'FAILED'
    s.close()


def test_ack_dedup_restart_and_level_switch_keep_cooldown(tmp_path):
    s = direct(tmp_path)
    result = s.agent.tick()
    assert s.agent.prepare_playback(result.output_id)
    assert not s.agent.prepare_playback(result.output_id)
    s.agent.confirm_delivery(result.output_id, delivered=True)
    s.agent.companion.preferences.update(proactive_level='high')
    s.agent.refresh_candidates(force=True)
    assert s.agent.tick().action.value != 'INTERVENE'
    assert s.agent.logger.get(result.output_id)['delivery_status'] == 'DELIVERED'
    s.close()


def test_high_only_real_context_and_no_repeat(tmp_path):
    s = direct(tmp_path, 'medium')
    s.agent.memory.facts = [dict(memory_id='interest', memory_type='interest', content='천체 사진',
        created_at=s.clock.now().isoformat(), confidence=.95)]
    # 기존 Task 출처를 명시적으로 취소한다.
    s.agent.memory.facts.append(dict(memory_id='task', memory_type='task', content='발표 준비 미완료', status='cancelled'))
    s.agent.refresh_candidates(force=True)
    assert s.agent.tick().action.value != 'INTERVENE'
    s.agent.companion.preferences.update(proactive_level='high')
    result = s.agent.tick()
    assert result.action.value == 'INTERVENE'
    assert '천체 사진' in s.agent.queue.get(result.candidate_id).intervention_content
    s.agent.confirm_delivery(result.output_id, delivered=True)
    s.clock.advance(2000)
    s.agent.refresh_candidates(force=True)
    assert not s.agent.queue.ready(s.clock.now())
    s.close()


@pytest.mark.parametrize('level', ['low', 'medium', 'high'])
def test_safety_gate_identical(tmp_path, level):
    s = direct(tmp_path, level)
    s.agent.intervention_gate = lambda: 'DND'
    assert s.agent.tick().action.value != 'INTERVENE'
    s.close()


def test_direct_voice_ack_and_followup_same_connection(tmp_path):
    import time
    import json
    from proactive_v2.tests.test_visual_intent_live import attach_voice, generated
    from proactive_v1.companion_dialogue import CompanionDialogue
    s = direct(tmp_path)
    voice, sent, played = attach_voice(s)
    s.agent.dialogue = CompanionDialogue(voice)
    voice._ready_since = time.monotonic()-2
    result = s.agent.tick()
    generated(voice, result, 'direct-response')
    voice.play_output(*voice._play_queue.get_nowait())
    assert played == [True]
    assert s.agent.logger.get(result.output_id)['delivery_status'] == 'DELIVERED'
    assert s.agent.permission.active() is None
    voice.handle_event(dict(type='input_audio_buffer.speech_started', item_id='answer'))
    voice.handle_event(dict(type='input_audio_buffer.speech_stopped', item_id='answer'))
    transcript = dict(type='conversation.item.input_audio_transcription.completed', item_id='answer', transcript='그 준비를 어떻게 하면 좋을까?')
    voice.handle_event(transcript)
    requests = [json.loads(e) for e in sent if json.loads(e)['type']=='response.create']
    assert len(requests)==2
    reply = requests[-1]
    assert reply['response']['metadata']['proactive_kind']=='DIALOGUE'
    assert reply['response']['tools']==[]
    assert '그 준비' in str(reply['response']['input'])
    voice.handle_event(transcript)
    assert len([e for e in sent if json.loads(e)['type']=='response.create'])==2
    from types import SimpleNamespace
    generated(voice, SimpleNamespace(output_id=reply['event_id']), 'dialogue-response')
    voice.play_output(*voice._play_queue.get_nowait())
    assert played==[True,True]
    assert s.agent.logger.get(reply['event_id'])['delivery_status']=='DELIVERED'
    s.close()


def test_low_allows_important_or_imminent_not_expiry_only(tmp_path):
    s = direct(tmp_path, 'low')
    s.agent.refresh_candidates()
    candidate = s.agent.queue.ready(s.clock.now())[0]
    policy = s.agent.companion
    assert not policy.eligible(candidate)
    assert policy.eligible(replace(candidate, priority=4))
    assert policy.eligible(replace(candidate, deadline_at=(s.clock.now()+timedelta(minutes=20)).isoformat()))
    assert not policy.eligible(replace(candidate, expires_at=s.clock.now()+timedelta(minutes=2)))
    s.close()


def test_failed_output_retry_and_unknown_never_replayed(tmp_path):
    from proactive_v2.tests.test_visual_intent_live import pixels
    from proactive_v2.tests.test_visual_intent_bridge import RAW
    from proactive_v1.models import SensorSnapshot
    def current(s):
        import numpy as np
        frame=np.roll(pixels(),int(s.clock.now().timestamp())%5+1,axis=0)
        s.publish_frame(frame,s.clock.now())
        ticket=s.begin_analysis([dict(image=frame,timestamp=(s.clock.now()+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)])
        s.accept_result(ticket,dict(raw=RAW,error=None,latency_s=1))
        s.agent.ingest(SensorSnapshot(s.clock.now(),person_count=1,camera_available=True,audio_available=True,speech_activity=False,sound_rms=.001))
    s = direct(tmp_path)
    result = s.agent.tick()
    s.agent.confirm_delivery(result.output_id, delivered=False)
    assert s.agent.tick().action.value=='WAIT'
    s.clock.advance(31)
    current(s)
    retry = s.agent.tick()
    assert retry.output_id != result.output_id
    assert retry.action.value=='INTERVENE', retry.reason
    s.agent.logger.finish_delivery(retry.output_id,DeliveryStatus.UNKNOWN,at=s.clock.now())
    s.clock.advance(1900)
    current(s)
    assert s.agent.tick().action.value=='WAIT'
    s.close()


def test_dnd_not_masked_by_recent_general_speech(tmp_path):
    s = direct(tmp_path)
    s.voice.speech_active.return_value=False
    s.bridge.settings=replace(s.bridge.settings,dnd_start='00:00',dnd_end='00:00')
    s.note_general_speech()
    assert s.bridge.block_reason()=='일반 대화 뒤 대기'
    assert s.dialogue_block_reason()=='DND'
    s.close()


def test_final_device_gate_rechecks_pause_after_dialogue_prepare(tmp_path):
    from unittest.mock import patch
    from proactive_v2.tests.test_visual_intent_live import attach_voice
    from proactive_v1.companion_dialogue import CompanionDialogue
    from proactive_v1.models import DecisionAction
    s=direct(tmp_path)
    voice,_,_=attach_voice(s)
    s.agent.dialogue=CompanionDialogue(voice)
    s.agent.dialogue.origin='origin'
    s.agent.dialogue.until=s.clock.now()+timedelta(seconds=60)
    f=s.agent.extractor.extract(s.agent.context)
    row=s.agent._record('reply',f,s.agent.predictor.predict(f),DecisionAction.INTERVENE,None,'reply')
    row.update(output_kind='DIALOGUE',dialogue_origin='origin')
    s.agent.logger.log(row)
    assert s.agent.prepare_playback('reply')
    s.handle_text('/proactive pause')
    voice._playing_output_id='reply'
    with patch('proactive_v2.visual_intent_live.play_pcm') as play:
        assert not s._play(b'\0\0'*10,None,s.stop)
        play.assert_not_called()
    s.close()


def test_active_followup_conversation_blocks_new_topic(tmp_path):
    from types import SimpleNamespace
    s=direct(tmp_path,'high')
    s.agent.dialogue=SimpleNamespace(origin='previously-delivered',until=s.clock.now()+timedelta(seconds=60))
    result=s.agent.tick()
    assert result.action.value=='WAIT'
    assert result.reason=='active_companion_dialogue'
    s.agent.dialogue=None
    s.close()


def test_live_default_medium_and_level_does_not_enable_off(tmp_path):
    s=service(tmp_path,permission_mode=False)
    ready(s)
    assert s.agent.companion.preferences.get()['proactive_level']=='medium'
    s.handle_text('/proactive pause')
    s.handle_text('/proactive level high')
    assert s.agent.tick().action.value=='WAIT'
    assert not s.agent.companion.preferences.get()['proactive_enabled']
    s.handle_text('/proactive on')
    assert s.agent.tick().action.value=='INTERVENE'
    s.close()


def test_partial_audio_failure_is_unknown_not_retried(tmp_path):
    s=direct(tmp_path)
    result=s.agent.tick()
    with s.store.transaction():
        row=s.agent.logger.get(result.output_id)
        row['actual_audio_started_at']=s.clock.now().isoformat()
        s.agent.logger._update(row)
    s.agent.confirm_delivery(result.output_id,delivered=False)
    assert s.agent.logger.get(result.output_id)['delivery_status']=='UNKNOWN'
    assert not s.agent.queue.ready(s.clock.now(),retry_seconds=0)
    s.close()


def test_late_transcript_started_within_window_is_accepted_and_decline_preserved(tmp_path):
    import time
    from proactive_v2.tests.test_visual_intent_live import attach_voice
    from proactive_v1.companion_dialogue import CompanionDialogue
    s=direct(tmp_path,'high')
    voice,_,_=attach_voice(s)
    voice._ready_since=time.monotonic()-2
    dialogue=s.agent.dialogue=CompanionDialogue(voice)
    result=s.agent.tick()
    s.agent.confirm_delivery(result.output_id,delivered=True)
    dialogue.delivered(result.output_id)
    s.clock.advance(59)
    dialogue.event(dict(type='input_audio_buffer.speech_started',item_id='late'))
    s.clock.advance(2)
    dialogue.event(dict(type='conversation.item.input_audio_transcription.completed',item_id='late',transcript='지금 말하지 마'))
    assert dialogue.origin is None
    record=s.agent.logger.get(result.output_id)
    assert record['user_response_at'] and record['direct_declined_until']
    s.agent.companion.preferences.update(proactive_level='low')
    s.agent.companion.preferences.update(proactive_level='high')
    assert s.agent.companion.hold_reason(s.agent)=='direct_decline_cooldown'
    s.close()


@pytest.mark.parametrize('level',['low','medium','high'])
def test_actual_vlm_activity_blocks_even_important_task(tmp_path,level):
    import json
    from proactive_v2.tests.test_visual_intent_bridge import RAW
    s=direct(tmp_path,level)
    s.agent.memory.facts[0]['importance']=5
    s.clock.advance(.1)
    raw=json.loads(RAW)
    raw.update(intent='CONTINUING_ACTIVITY',decision='WAIT')
    assert s.bridge.accept(json.dumps(raw),s.clock.now(),{})
    assert s.agent.tick().action.value=='WAIT'
    assert not s.voice.send_event.called
    s.close()


def test_private_and_unreliable_context_never_become_direct_candidates(tmp_path):
    s=direct(tmp_path,'high')
    s.agent.memory.facts[0]['scope']='sensitive'
    fact=dict(memory_id='interest',memory_type='interest',content='보관된 관심사',created_at=s.clock.now().isoformat())
    for confidence in (float('nan'),float('inf'),1.1,.7):
        assert s.agent.companion.context_candidates([dict(fact,confidence=confidence)])==[]
    assert s.agent.tick().action.value=='WAIT'
    s.close()


def test_existing_candidate_payload_gets_deadline_on_refresh(tmp_path):
    import json
    s=direct(tmp_path,'low')
    s.agent.refresh_candidates()
    candidate=s.agent.queue.ready(s.clock.now())[0]
    with s.store.transaction():
        payload=json.loads(s.store.connection.execute('SELECT payload FROM candidates WHERE candidate_id=?',(candidate.candidate_id,)).fetchone()[0])
        payload.pop('deadline_at',None)
        payload.pop('context_kind',None)
        s.store.connection.execute('UPDATE candidates SET payload=? WHERE candidate_id=?',(json.dumps(payload),candidate.candidate_id))
    s.agent.queue.add(replace(candidate,deadline_at=(s.clock.now()+timedelta(minutes=10)).isoformat()))
    assert s.agent.companion.eligible(s.agent.queue.get(candidate.candidate_id))
    s.close()
