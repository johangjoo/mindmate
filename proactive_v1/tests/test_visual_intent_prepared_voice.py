"""질문 음성 캐시는 준비와 실제 허락/전달 상태를 분리해야 한다."""
import base64
import json
from unittest.mock import patch
from datetime import timedelta

from proactive_v1.tests.test_visual_intent_live import service,ready,attach_voice,tmp_path,pixels


def finish_preparation(voice,*,completed=True):
    key=voice._preparation_id
    voice.handle_event(dict(type='response.created',response=dict(id='prepared',metadata=dict(visual_intent_preparation=key))))
    voice.handle_event(dict(type='response.output_audio.delta',response_id='prepared',delta=base64.b64encode(b'\1\0'*100).decode()))
    voice.handle_event(dict(type='response.done',response=dict(id='prepared',status='completed' if completed else 'failed')))


def test_prepared_question_does_not_start_permission_until_actual_playback(tmp_path):
    s=service(tmp_path);ready(s);voice,sent,played=attach_voice(s)
    assert voice.prepare_question(s.agent.settings.question_text)
    event=json.loads(sent[-1])
    assert event['response']['conversation']=='none' and event['response']['input']==[]
    assert s.agent.permission.active() is None
    finish_preparation(voice)
    assert not played and s.agent.permission.active() is None
    count=len(sent)
    question=s.agent.tick()
    assert question.action.value=='ASK_PERMISSION' and len(sent)==count
    assert s.agent.permission.active()['state']=='REQUESTED'
    voice.play_output(*voice._play_queue.get_nowait())
    assert played==[True]
    assert s.agent.permission.active()['state']=='AWAITING_RESPONSE'
    assert s.agent.logger.get(question.output_id)['delivery_status']=='DELIVERED'
    voice.play_output(question.output_id,b'\1\0'*100)
    assert played==[True]
    s.close()


def test_cached_question_still_rechecks_scene_before_audio(tmp_path):
    s=service(tmp_path);ready(s);voice,_,played=attach_voice(s)
    voice.prepare_question(s.agent.settings.question_text);finish_preparation(voice)
    question=s.agent.tick()
    s.clock.advance(1);s.publish_frame(255-pixels(),s.clock.now())
    voice.play_output(*voice._play_queue.get_nowait())
    assert played==[]
    assert s.agent.logger.get(question.output_id)['delivery_status']=='FAILED'
    s.close()


def test_failed_preparation_falls_back_without_fake_delivery(tmp_path):
    s=service(tmp_path);ready(s);voice,sent,played=attach_voice(s)
    voice.prepare_question(s.agent.settings.question_text);finish_preparation(voice,completed=False)
    question=s.agent.tick()
    assert question.action.value=='ASK_PERMISSION' and not played
    assert json.loads(sent[-1])['response']['metadata']['proactive_output_id']==question.output_id
    assert s.agent.permission.active()['state']=='REQUESTED'
    s.close()


def test_closing_during_preparation_never_looks_up_fake_output(tmp_path):
    s=service(tmp_path);ready(s);voice,_,_=attach_voice(s)
    voice.prepare_question(s.agent.settings.question_text)
    assert s.agent.permission.active() is None
    s.close()
    assert voice.stop.is_set()


def test_preparation_timeout_releases_connection_without_fabricated_permission(tmp_path):
    s=service(tmp_path);ready(s);voice,_,_=attach_voice(s)
    voice.prepare_question(s.agent.settings.question_text)
    with patch('proactive_v1.visual_intent_live.time.monotonic',return_value=voice._preparation_started+16):
        voice.poll_preparation()
    assert voice.stop.is_set() and not voice.is_ready()
    assert s.agent.permission.active() is None
    assert voice.last_error=='permission_audio_prepare_timeout'
    assert s.status()['frame_sampling']=='uniform'
    s.close()
