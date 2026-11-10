from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock
import numpy as np

from proactive_v1.clock import FakeClock
from proactive_v1.memory import MockMemoryAdapter
from proactive_v1.storage import SQLiteStore
from proactive_v1.vlm_config import VLMSettings
from proactive_v2.visual_intent_bridge import IntentBridgeSettings
from proactive_v2.tests.test_visual_intent_bridge import NOW,RAW
from proactive_v1.models import SensorSnapshot
import pytest


@pytest.fixture
def tmp_path():
    from pathlib import Path
    from tempfile import TemporaryDirectory
    directory=Path(__file__).resolve().parents[2]/'proactive_v1/runtime/tmp'
    directory.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=directory) as path:yield Path(path)


def service(tmp_path,permission_mode=True):
    from proactive_v2.visual_intent_live import VisualIntentLiveService
    voice=Mock();voice.is_ready.return_value=True;voice.audio_ready.return_value=True
    s=VisualIntentLiveService(replace(VLMSettings(),enabled=True,max_pixels=262144,max_new_tokens=640),
        SimpleNamespace(is_connected=True,is_session_configured=True,is_responding=False),
        intent_settings=IntentBridgeSettings(enabled=True),clock=FakeClock(NOW),store=SQLiteStore(),
        memory=MockMemoryAdapter([dict(memory_id='task',memory_type='task',content='발표 준비 미완료',created_at=NOW.isoformat())]),
        voice=voice,run_directory=tmp_path,emit=lambda e:None,permission_mode=permission_mode)
    return s


def pixels():
    return np.random.default_rng(1).integers(20,200,(64,64,3),dtype=np.uint8)


def ready(s):
    s.model_state='ready';s.bridge.model_ready=True
    s.publish_frame(pixels(),s.clock.now())
    ticket=s.begin_analysis([dict(image=pixels(),timestamp=(NOW+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)])
    s.accept_result(ticket,dict(raw=RAW,error=None,latency_s=1))
    s.agent.ingest(SensorSnapshot(s.clock.now(),person_count=1,camera_available=True,audio_available=True,speech_activity=False,sound_rms=.001))
    return ticket


def test_live_ask_reaches_existing_agent_without_rest_votes(tmp_path):
    s=service(tmp_path);ready(s)
    assert s.agent.tick().action.value=='ASK_PERMISSION'
    assert s.voice.send_event.called
    s.close();assert s.voice.close.called


def test_late_ask_after_motion_is_held_and_never_relabels_model(tmp_path):
    s=service(tmp_path);ticket=ready(s)
    s.clock.advance(1);s.publish_frame(255-pixels(),s.clock.now())
    s.accept_result(ticket,dict(raw=RAW,error=None,latency_s=1))
    assert 'scene_changed' in s.block_reason()
    assert s.agent.tick().action.value=='WAIT'
    assert s.last_inference['raw']==RAW
    s.close()


def test_failure_and_no_task_are_separate_from_model_decision(tmp_path):
    s=service(tmp_path);ticket=ready(s)
    s.accept_result(ticket,dict(raw='',error='GPU failure'))
    assert s.bridge.latest() is None
    assert s.agent.tick().action.value=='WAIT'
    s.close()


def test_participant_labels_are_separate_and_require_explicit_analysis_id(tmp_path):
    s=service(tmp_path);ticket=ready(s)
    assert s.handle_text('/intent label '+ticket['analysis_id']+' WAIT RESTING 질문받기 싫음')
    assert s.last_inference['raw']==RAW
    assert (tmp_path/'participant_labels.jsonl').exists()
    s.close()


def attach_voice(s):
    from proactive_v2.visual_intent_live import LiveIntentVoice
    from proactive_v1.laptop import LaptopSettings
    from proactive_v1.output import RealtimeOutputAdapter
    sent=[];played=[]
    voice=LiveIntentVoice(LaptopSettings(echo_tail_seconds=0),s._emit_voice,
        play=lambda *a:played.append(True) or True,on_general_speech=s.note_general_speech)
    voice.runtime=s.runtime;voice.live_service=s;voice._ws=SimpleNamespace(send=lambda event:sent.append(event),close=lambda:None)
    voice._ready.set();s.voice=voice;s._output=RealtimeOutputAdapter(voice.send_event,voice.is_ready)
    return voice,sent,played


def generated(voice,output,rid):
    import base64
    voice.handle_event(dict(type='response.created',response=dict(id=rid,metadata=dict(proactive_output_id=output.output_id))))
    voice.handle_event(dict(type='response.output_audio.delta',response_id=rid,delta=base64.b64encode(b'\0\0'*20).decode()))
    voice.handle_event(dict(type='response.done',response=dict(id=rid,status='completed')))


@pytest.mark.parametrize('answer,action',[('네.','INTERVENE'),('아니요.','WAIT')])
def test_voice_transcription_ack_and_no_duplicate(tmp_path,answer,action):
    s=service(tmp_path);ready(s);voice,sent,played=attach_voice(s)
    question=s.agent.tick();assert question.action.value=='ASK_PERMISSION'
    generated(voice,question,'q')
    assert not played and s.agent.permission.active()['state']=='REQUESTED'
    voice.play_output(*voice._play_queue.get_nowait())
    assert s.agent.logger.get(question.output_id)['delivery_status']=='DELIVERED'
    voice.play_output(question.output_id,b'\0\0');assert len(played)==1
    voice.handle_event(dict(type='input_audio_buffer.speech_started',item_id='u'))
    voice.handle_event(dict(type='input_audio_buffer.speech_stopped',item_id='u'))
    voice.handle_event(dict(type='conversation.item.input_audio_transcription.completed',item_id='u',transcript=answer))
    result=s.agent.tick();assert result.action.value==action
    if action=='INTERVENE':
        generated(voice,result,'n');voice.play_output(*voice._play_queue.get_nowait())
        assert s.agent.tick().action.value=='IGNORE' and len(played)==2
    s.close()


def test_voice_input_diagnostics_distinguish_outside_permission_without_transcript(tmp_path):
    s=service(tmp_path);ready(s);voice,_,_=attach_voice(s)
    events=[];voice.emit=events.append
    voice.handle_event(dict(type='input_audio_buffer.speech_started',item_id='outside'))
    voice.handle_event(dict(type='input_audio_buffer.speech_stopped',item_id='outside'))
    voice.handle_event(dict(type='conversation.item.input_audio_transcription.completed',item_id='outside',transcript='개인적인 발화'))
    observed=[e for e in events if e['type']=='voice_input_event']
    assert len(observed)==3
    assert observed[0]['permission_state'] is None and observed[0]['audio_ready'] is True
    assert observed[2]['event_kind']=='conversation.item.input_audio_transcription.completed'
    assert all('transcript' not in e for e in observed)
    s.close()


def test_move_during_tts_blocks_actual_audio_and_general_speech_holds(tmp_path):
    s=service(tmp_path);ready(s);voice,_,played=attach_voice(s)
    question=s.agent.tick();generated(voice,question,'q')
    s.clock.advance(1);s.publish_frame(255-pixels(),s.clock.now())
    voice.play_output(*voice._play_queue.get_nowait())
    assert not played and s.agent.logger.get(question.output_id)['delivery_status']=='FAILED'
    s.close()


def test_no_task_not_misreported_as_model_wait_and_test_task_not_persisted(tmp_path):
    from proactive_v2.visual_intent_live import TestTaskOverlay
    s=service(tmp_path);s.agent.memory=MockMemoryAdapter([]);ready(s)
    assert s.agent.tick().action.value=='IGNORE'
    assert s.bridge.latest()['decision']=='ASK_PERMISSION'
    original=MockMemoryAdapter([]);overlay=TestTaskOverlay(original,'발표 테스트',s.clock,s.emit)
    assert overlay.retrieve()[0]['memory_id'].startswith('visual-intent-test:')
    assert original.retrieve()==[]
    s.close()


def test_voice_delivery_keeps_origin_analysis_when_new_result_arrives(tmp_path):
    import json
    s=service(tmp_path);ticket=ready(s)
    question=s.agent.tick();s._last_analysis='newer-unrelated-result'
    s._emit_voice(dict(type='delivery',output_id=question.output_id,delivered=True))
    rows=[json.loads(line) for line in (tmp_path/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    assert rows[-1]['analysis_id']==ticket['analysis_id']
    assert rows[-1]['latest_analysis_id']=='newer-unrelated-result'
    s.close()


def test_general_voice_and_stale_camera_hold_but_no_answer_never_notifies(tmp_path):
    s=service(tmp_path);ready(s);voice,_,_=attach_voice(s)
    voice.handle_event(dict(type='input_audio_buffer.speech_started',item_id='ordinary-speech'))
    assert s.block_reason()=='user_speaking'
    voice.handle_event(dict(type='input_audio_buffer.speech_stopped',item_id='ordinary-speech'))
    assert '일반 대화' in s.block_reason()
    s.close()
    s=service(tmp_path);ready(s);voice,_,_=attach_voice(s)
    question=s.agent.tick();voice.play_output(question.output_id,b'\0\0')
    s.clock.advance(31)
    assert s.agent.tick().action.value=='WAIT' and 'stale' in s.block_reason()
    s.close()


def test_start_twice_opens_one_sensor_owner_and_close_stops_workers(tmp_path):
    from unittest.mock import patch
    import time
    s=service(tmp_path);worker=Mock();worker.metadata={};worker.process=None;s.worker=worker
    sensor=Mock();sensor.read.return_value=([],{})
    with patch('proactive_v1.laptop_sensors.LaptopSensors',return_value=sensor) as factory:
        s.start();s.start()
        deadline=time.monotonic()+2
        while not sensor.read.called and time.monotonic()<deadline:time.sleep(.01)
        s.close();s.close()
        factory.assert_called_once();sensor.close.assert_called_once()
        s.voice.connect.assert_called_once();s.voice.close.assert_called_once()
        assert worker.close.called and not any(t.is_alive() for t in s._threads)


def test_long_general_speech_hold_starts_again_at_end(tmp_path):
    s=service(tmp_path);ready(s);voice,_,_=attach_voice(s)
    voice.handle_event(dict(type='input_audio_buffer.speech_started',item_id='long-speech'))
    s.clock.advance(20)
    voice.handle_event(dict(type='input_audio_buffer.speech_stopped',item_id='long-speech'))
    assert '일반 대화' in s.bridge.block_reason()
    s.close()


def test_observation_and_analysis_id_stay_atomic_during_accept(tmp_path):
    from unittest.mock import patch
    s=service(tmp_path);a=ready(s);s.clock.advance(1)
    b=s.begin_analysis([dict(image=pixels(),timestamp=(s.clock.now()+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)])
    original=s.bridge.accept
    def interleaved(*args,**kwargs):
        snapshot=s.situation()
        assert snapshot['raw']==RAW and snapshot['analysis_id']==a['analysis_id']
        return original(*args,**kwargs)
    with patch.object(s.bridge,'accept',side_effect=interleaved):
        s.accept_result(b,dict(raw=RAW,error=None,latency_s=1))
    assert s.situation()['analysis_id']==b['analysis_id']
    s.close()


def test_new_result_cannot_temporarily_authorize_old_stale_ask(tmp_path):
    from unittest.mock import patch
    s=service(tmp_path);s.model_state='ready';s.bridge.model_ready=True
    s.publish_frame(pixels(),s.clock.now())
    a=s.begin_analysis([dict(image=pixels(),timestamp=(NOW+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)])
    s.clock.advance(1);s.publish_frame(255-pixels(),s.clock.now())
    s.accept_result(a,dict(raw=RAW,error=None,latency_s=1))
    assert 'scene_changed' in s.block_reason()
    b=s.begin_analysis([dict(image=255-pixels(),timestamp=(s.clock.now()+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)])
    original=s.bridge.accept
    def interleaved(*args,**kwargs):
        assert 'scene_changed' in s.block_reason()
        return original(*args,**kwargs)
    with patch.object(s.bridge,'accept',side_effect=interleaved):s.accept_result(b,dict(raw=RAW,error=None,latency_s=1))
    assert s.block_reason() is None
    s.close()
