"""실제 장치는 별도 검증하고 여기서는 시간/경합/설정 계약을 검증한다."""
from dataclasses import replace
from datetime import timedelta
import json
import threading
from unittest.mock import Mock,patch

import pytest

from proactive_v2.tests.test_visual_intent_live import service,ready,pixels,tmp_path,attach_voice
from proactive_v2.tests.test_visual_intent_bridge import NOW,RAW
from proactive_v2.visual_intent_process import B10FrameBuffer,VisualIntentProcess
from proactive_v2.visual_intent_bridge import IntentBridgeSettings
from proactive_v1.vlm_config import VLMSettings


@pytest.mark.parametrize('window',[5,10])
def test_configurable_buffer_retains_real_offsets(window):
    buffer=B10FrameBuffer(window_seconds=window)
    for i in range(45):buffer.publish(pixels(),NOW+timedelta(seconds=i*.5))
    frames=buffer.latest(NOW+timedelta(seconds=22))
    assert [f['timestamp']-frames[-1]['timestamp'] for f in frames]==[-window,-window/2,0]
    assert len(buffer.frames)<=24


def test_five_second_contract_and_token_budget_reach_backend():
    from proactive_v2.visual_intent import VisualIntentEstimator
    from experiments.activity_recognition.vlm_ab.root_cause_backend import image_content
    frames=[dict(timestamp=t) for t in (10,12.5,15)]
    assert [c['text'].split(':')[0] for c in image_content(frames) if c['type']=='text']==['T-5','T-2.5','T']
    backend=Mock();backend.infer.return_value=dict(raw=RAW)
    VisualIntentEstimator(backend,max_new_tokens=160).estimate(frames)
    assert backend.infer.call_args.kwargs['max_new_tokens']==160
    assert 'T-10' not in backend.infer.call_args.args[0]


def test_start_interval_does_not_add_sleep_after_slow_inference(tmp_path):
    s=service(tmp_path);s.worker=Mock();s.worker.metadata={};s.worker.process=None
    s.buffer=Mock();s.buffer.latest.side_effect=[
        [dict(image=pixels(),timestamp=(NOW+timedelta(seconds=d+i)).timestamp()) for d in (-10,-5,0)] for i in (0,4)]
    mono=[0.];starts=[]
    def infer(frames):
        starts.append(mono[0]);mono[0]+=4
        if len(starts)==2:s.stop.set()
        return dict(raw=RAW,latency_s=4)
    s.worker.infer.side_effect=infer
    original_wait=s.stop.wait
    def wait(seconds):
        mono[0]+=seconds
        return s.stop.is_set()
    with patch('proactive_v2.visual_intent_live.time.monotonic',side_effect=lambda:mono[0]),patch.object(s.stop,'wait',side_effect=wait):
        s._vlm_loop()
    assert starts==[0,4]
    s.close()


def test_old_generated_question_cannot_borrow_new_epoch_permission(tmp_path):
    s=service(tmp_path);ready(s);voice,_,played=attach_voice(s)
    voice.live_service=s
    old=s.agent.tick()
    s.clock.advance(1);s.publish_frame(255-pixels(),s.clock.now())
    ticket=s.begin_analysis([dict(image=255-pixels(),timestamp=(s.clock.now()+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)])
    s.accept_result(ticket,dict(raw=RAW,latency_s=1))
    assert s.block_reason() is None
    voice.play_output(old.output_id,b'\0\0'*20)
    assert not played
    assert s.agent.logger.get(old.output_id)['delivery_status']=='FAILED'
    s.close()


def test_frame_arriving_between_selection_and_begin_is_not_forgotten(tmp_path):
    s=service(tmp_path);ready(s)
    frames=[dict(image=pixels(),timestamp=(NOW+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)]
    s.clock.advance(1);s.publish_frame(255-pixels(),s.clock.now())
    ticket=s.begin_analysis(frames)
    assert not s.accept_result(ticket,dict(raw=RAW,latency_s=1))
    assert s.block_reason() is not None
    s.close()


def test_scene_recheck_is_bounded_and_new_rest_recovers(tmp_path):
    s=service(tmp_path);ready(s)
    for i in range(6):
        s.clock.advance(1);frame=pixels() if i%2 else 255-pixels()
        ticket=s.begin_analysis([dict(image=frame,timestamp=(s.clock.now()+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)])
        s.clock.advance(1);s.publish_frame(255-frame,s.clock.now())
        s.accept_result(ticket,dict(raw=RAW,latency_s=1))
        assert s.block_reason() is not None
    rows=[json.loads(line) for line in (tmp_path/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    assert any(r['type']=='scene_recheck_exhausted' for r in rows)
    s.clock.advance(1);s.publish_frame(pixels(),s.clock.now())
    ticket=s.begin_analysis([dict(image=pixels(),timestamp=(s.clock.now()+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)])
    assert s.accept_result(ticket,dict(raw=RAW,latency_s=1))
    assert s.block_reason() is None
    s.close()


def test_manual_transition_marker_is_not_general_chat_or_model_truth(tmp_path):
    s=service(tmp_path)
    assert s.handle_text('/intent mark TAKING_BREAK phone released')
    rows=[json.loads(line) for line in (tmp_path/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    marker=next(r for r in rows if r['type']=='behavior_marker')
    assert marker['source']=='participant_console_entry'
    assert marker['occurred_at']==NOW.isoformat()
    assert marker['intent']=='TAKING_BREAK'
    assert s.bridge.latest() is None
    s.close()


def test_starting_fresh_analysis_never_authorizes_unconfirmed_old_result(tmp_path):
    s=service(tmp_path);ready(s)
    s.clock.advance(1)
    old=[dict(image=pixels(),timestamp=(s.clock.now()+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)]
    s.clock.advance(1);s.publish_frame(255-pixels(),s.clock.now())
    late=s.begin_analysis(old)
    assert not s.accept_result(late,dict(raw=RAW,latency_s=1))
    fresh=[dict(image=255-pixels(),timestamp=(s.clock.now()+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)]
    current=s.begin_analysis(fresh)
    assert s.block_reason() is not None
    assert s.agent.tick().action.value!='ASK_PERMISSION'
    assert s.accept_result(current,dict(raw=RAW,latency_s=1))
    assert s.block_reason() is None
    s.close()


def test_analysis_identity_cache_is_bounded_even_when_every_result_fails(tmp_path):
    s=service(tmp_path)
    frames=[dict(image=pixels(),timestamp=(NOW+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)]
    for i in range(520):
        ticket=s.begin_analysis(frames)
        s.accept_result(ticket,dict(raw='',error='test_failure'))
    assert len(s._analysis_ids)<=512
    s.close()


def test_granted_notification_waits_for_fresh_rest_but_never_reuses_old_question(tmp_path):
    from proactive_v2.tests.test_visual_intent_live import generated
    s=service(tmp_path);ready(s);voice,_,played=attach_voice(s)
    question=s.agent.tick();generated(voice,question,'question');voice.play_output(*voice._play_queue.get_nowait())
    s.agent.handle_permission(question.probe_id,'네',response_id='human_yes')
    notification=s.agent.tick();assert notification.action.value=='INTERVENE'
    generated(voice,notification,'notification')
    s.clock.advance(1);s.publish_frame(255-pixels(),s.clock.now())
    def refreshed(seconds):
        frames=[dict(image=255-pixels(),timestamp=(s.clock.now()+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)]
        s.accept_result(s.begin_analysis(frames),dict(raw=RAW,latency_s=1))
        return False
    with patch.object(s.stop,'wait',side_effect=refreshed):voice.play_output(notification.output_id,b'\1\0'*20)
    assert len(played)==2
    assert s.agent.logger.get(notification.output_id)['delivery_status']=='DELIVERED'
    s.close()


@pytest.mark.parametrize('resume',[True,False])
def test_notification_recheck_cannot_override_activity_or_timeout(tmp_path,resume):
    from proactive_v2.tests.test_visual_intent_live import generated
    s=service(tmp_path);ready(s);voice,_,played=attach_voice(s)
    question=s.agent.tick();generated(voice,question,'q');voice.play_output(*voice._play_queue.get_nowait())
    s.agent.handle_permission(question.probe_id,'네',response_id='yes')
    notification=s.agent.tick();generated(voice,notification,'n')
    s.clock.advance(1);s.publish_frame(255-pixels(),s.clock.now())
    ticks=[0.]
    def advance(seconds):
        ticks[0]+=1
        if resume:
            frames=[dict(image=255-pixels(),timestamp=(s.clock.now()+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)]
            wait=json.dumps(dict(past='rest',now='using phone',intent='RESUMING_ACTIVITY',decision='WAIT',reason='phone in use'))
            s.accept_result(s.begin_analysis(frames),dict(raw=wait,latency_s=1))
        return False
    with patch('proactive_v2.visual_intent_live.time.monotonic',side_effect=lambda:ticks[0]),patch.object(s.stop,'wait',side_effect=advance):
        voice.play_output(*voice._play_queue.get_nowait())
    assert len(played)==1
    assert s.agent.logger.get(notification.output_id)['delivery_status']=='FAILED'
    assert ticks[0]<=8
    s.close()


def test_explicit_test_snapshot_saves_only_one_triplet(tmp_path):
    s=service(tmp_path);s.task_mode='real_plus_explicit_test'
    s.intent_settings=replace(s.intent_settings,save_test_frames=True)
    ready(s);ready(s)
    assert len(list((tmp_path/'test_input').glob('*.png')))==3
    s.close()


def test_sensor_loop_respects_configured_poll_interval(tmp_path):
    s=service(tmp_path);sensor=Mock();sensor.read.return_value=([],{})
    waits=[]
    def wait(seconds):waits.append(seconds);s.stop.set();return True
    with patch('proactive_v1.laptop_sensors.LaptopSensors',return_value=sensor),patch.object(s.stop,'wait',side_effect=wait):
        s._sensor_loop()
    assert waits==[s.devices.camera_interval_seconds]
    s.close()


def test_user_shutdown_during_model_load_is_not_reported_as_model_failure(tmp_path):
    s=service(tmp_path);s.worker=Mock();s.worker.process=None
    def loading():s.stop.set();raise RuntimeError('worker_closed')
    s.worker.start.side_effect=loading
    s._vlm_loop()
    rows=[json.loads(line) for line in (tmp_path/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    assert not any(row['type']=='vlm_failed' for row in rows)
    assert s.model_state=='stopped'
    s.close()


def test_fresh_result_wakes_agent_before_short_remaining_ttl_expires(tmp_path):
    """130.551초 사례: 다음 1초 tick을 기다리면 이미 결과가 만료된다."""
    s=service(tmp_path);ready(s)
    assert s._decision_wakeup.is_set()
    s._decision_wakeup.clear()
    s.clock.advance(1);s.publish_frame(pixels(),s.clock.now())
    ticket=s.begin_analysis([dict(image=pixels(),timestamp=(s.clock.now()+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)])
    s.clock.advance(9.8);s.publish_frame(pixels()+1,s.clock.now())
    assert s.accept_result(ticket,dict(raw=RAW,latency_s=9.8))
    assert s._decision_wakeup.is_set()
    s.close()


@pytest.mark.parametrize('window,mode,expected',[(10,'recent',[-10,-1,0]),(5,'recent',[-5,-1,0]),(10,'uniform',[-10,-5,0])])
def test_frame_sampling_mode_uses_actual_nearest_timestamps(window,mode,expected):
    buffer=B10FrameBuffer(window_seconds=window,sampling=mode)
    for i in range(23):buffer.publish(pixels(),NOW+timedelta(seconds=i*.5))
    frames=buffer.latest(NOW+timedelta(seconds=11))
    assert [f['timestamp']-frames[-1]['timestamp'] for f in frames]==expected
    from experiments.activity_recognition.vlm_ab.root_cause_backend import image_content
    content=image_content(frames)
    assert content[-2]['text'].startswith('T:')


def test_camera_change_during_result_accept_is_logged_as_unusable(tmp_path):
    s=service(tmp_path);ready(s)
    s.clock.advance(1);s.publish_frame(pixels(),s.clock.now())
    ticket=s.begin_analysis([dict(image=pixels(),timestamp=(s.clock.now()+timedelta(seconds=d)).timestamp()) for d in (-10,-5,0)])
    accept=s.bridge.accept
    def change(*args,**kwargs):
        result=accept(*args,**kwargs)
        s.clock.advance(1);s.publish_frame(255-pixels(),s.clock.now())
        return result
    with patch.object(s.bridge,'accept',side_effect=change):
        assert not s.accept_result(ticket,dict(raw=RAW,latency_s=1))
    rows=[json.loads(line) for line in (tmp_path/'events.jsonl').read_text(encoding='utf-8').splitlines()]
    assert rows[-1]['usable'] is False
    assert any(r['type']=='scene_invalidated' for r in rows)
    s.close()


def test_real_camera_cadence_does_not_starve_ten_second_triplets(tmp_path):
    """실측 .215초 read → .645초 저장으로 T-10 오차가 .325초가 되던 장애."""
    s=service(tmp_path)
    for i in range(70):
        at=NOW+timedelta(seconds=i*.215)
        frame=pixels().copy();frame[0,0,0]=i
        s.publish_frame(frame,at)
    selected=s.buffer.latest(at)
    assert selected is not None
    errors=[abs(f['timestamp']-selected[-1]['timestamp']-offset) for f,offset in zip(selected,(-10,-5,0))]
    assert max(errors)<=.25
    assert len(s.buffer.frames)<=64
    s.close()
