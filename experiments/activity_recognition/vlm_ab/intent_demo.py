"""실제 별도 GPU worker + 기존 Agent/SQLite + 명시적 합성 사용자/센서/Task 종단 재현."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
from types import SimpleNamespace

from proactive_v1.clock import FakeClock
from proactive_v1.memory import MockMemoryAdapter
from proactive_v1.models import DeliveryReceipt,DeliveryStatus,SensorSnapshot,jsonable
from proactive_v1.output import CallbackOutputAdapter
from proactive_v1.storage import SQLiteStore
from proactive_v1.visual_intent_bridge import IntentBridgeSettings,VisualIntentBridge
from proactive_v1.visual_intent_process import VisualIntentProcess
from .artifacts import write_json
from .data import local_path
from .output_latency_study import load_cases


def simulate(raw: str,path: Path | str,answer: str | None,*,expected_first_action: str,enabled: bool = True) -> dict:
    """허락/ACK는 합성 신호다. 실제 스피커나 사람에게 발화하지 않는다."""
    now=datetime(2026,10,27,3,tzinfo=timezone.utc);clock=FakeClock(now)
    store=SQLiteStore(path);messages=[]
    def deliver(message):
        messages.append(jsonable(message));return DeliveryReceipt(DeliveryStatus.ACCEPTED)
    item=VisualIntentBridge(IntentBridgeSettings(enabled=enabled),
        session=SimpleNamespace(is_connected=True,is_session_configured=True,is_responding=False),
        memory=MockMemoryAdapter([dict(memory_id='synthetic-presentation-task',memory_type='task',content='발표 준비 미완료',created_at=now.isoformat())]),
        output=CallbackOutputAdapter(deliver),store=store,clock=clock)
    # Archived capture seconds retain their original values in GPU input; only the simulated host clock is mapped here.
    item.accept(raw,now,dict(source='actual_gpu_archived_image_replay',host_clock='synthetic_rebased',user_acceptance='not_measured'))
    item.ingest(SensorSnapshot(now,person_count=1,camera_available=True,speech_activity=False,audio_available=True,sound_rms=.001))
    first=item.agent.tick();events=[dict(stage='first_tick',result=jsonable(first))]
    if first.action.value!=expected_first_action:
        store.close()
        raise AssertionError('expected '+expected_first_action+', got '+first.action.value)
    if first.action.value=='ASK_PERMISSION':
        allowed=item.agent.prepare_playback(first.output_id)
        if not allowed:raise RuntimeError('permission_playback_blocked')
        item.agent.confirm_delivery(first.output_id,delivered=True)  # simulated speaker completion
        events.append(dict(stage='simulated_permission_playback_ack',output_id=first.output_id))
        if answer is not None:
            response=item.agent.handle_permission(first.probe_id,answer,response_id='simulated-user-turn')
            assert response.accepted
            events.append(dict(stage='simulated_user_response',response=jsonable(response)))
        else:clock.advance(31)
        second=item.agent.tick();events.append(dict(stage='after_response_or_timeout',result=jsonable(second)))
        if second.action.value=='INTERVENE':
            if not item.agent.prepare_playback(second.output_id):raise RuntimeError('notification_playback_blocked')
            item.agent.confirm_delivery(second.output_id,delivered=True)
            events.append(dict(stage='simulated_notification_ack',output_id=second.output_id))
            assert item.agent.tick().action.value=='IGNORE'
        if answer=='응':assert second.action.value=='INTERVENE'
        else:assert second.action.value=='WAIT'
    observations=store.connection.execute('SELECT count(*) FROM visual_intent_observations').fetchone()[0]
    result=dict(actual_gpu_raw=raw,simulated_components=['Task memory adapter','sensor snapshots','connection state','YES/NO','speaker ACK','host clock'],
        real_participant_validation=False,real_voice_playback=False,messages=messages,events=events,sqlite_observations=observations)
    store.close();return result


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--simulate',action='store_true',required=True)
    parser.add_argument('--output',required=True)
    args=parser.parse_args();output=local_path(args.output);output.mkdir(parents=True,exist_ok=False)
    cases,_=load_cases();rest=next(c for c in cases if ':r02_rest:' in c['case_id']);phone=next(c for c in cases if ':r01_phone:' in c['case_id'])
    worker=VisualIntentProcess()
    try:
        worker.start();write_json(output/'worker_metadata.json',worker.metadata)
        rest_result=worker.infer(rest['frames']);write_json(output/'gpu_rest.json',rest_result)
        if rest_result.get('error') or rest_result['prediction']['decision']!='ASK_PERMISSION':raise RuntimeError('actual_rest_not_ask')
        phone_result=worker.infer(phone['frames']);write_json(output/'gpu_phone.json',phone_result)
        if phone_result.get('error') or phone_result['prediction']['decision']!='WAIT':raise RuntimeError('actual_phone_not_wait')
        # Also exercise live shared-array transport using identical decoded pixels, without opening a camera.
        import cv2
        array_frames=[dict(image=cv2.imread(f['_path']),timestamp=f['timestamp']) for f in rest['frames']]
        array_result=worker.infer(array_frames);write_json(output/'gpu_png_transport.json',array_result)
        assert array_result['raw']==rest_result['raw']
    finally:worker.close()
    for name,answer in [('yes','응'),('no','아니'),('unanswered',None)]:
        write_json(output/(name+'.json'),simulate(rest_result['raw'],output/(name+'.sqlite3'),answer,expected_first_action='ASK_PERMISSION'))
    write_json(output/'phone_wait.json',simulate(phone_result['raw'],output/'phone_wait.sqlite3',None,expected_first_action='WAIT'))
    write_json(output/'disabled.json',simulate(rest_result['raw'],output/'disabled.sqlite3',None,enabled=False,expected_first_action='WAIT'))
    print('Actual GPU ASK/WAIT and shared PNG transport verified; simulated YES/NO/unanswered/ACK flows saved.',flush=True)


if __name__=='__main__':main()
