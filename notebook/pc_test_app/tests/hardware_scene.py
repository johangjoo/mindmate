"""Explicit local-camera checks; never run by test discovery or the launcher.

--live-vlm sends at most two automatic observations to the configured desktop
service. It turns the camera off in finally; no frames/results are written.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))


async def wait_for(predicate, timeout=20):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(.1)
    raise TimeoutError('camera readiness timeout')


async def camera_modes():
    from dotenv import load_dotenv
    from pc_test_app.camera import DeskCamera
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    camera = DeskCamera(python=os.environ['MINDMATE_GESTURE_PYTHON'],
                        model=os.environ['MINDMATE_GESTURE_MODEL'])
    camera.share_frames = True
    try:
        camera.start()
        await wait_for(lambda: camera.hand_ack is False and camera.latest_frame() is not None)
        assert not camera.error and camera.hand_frames == 0
        owner = camera.process.pid
        await asyncio.sleep(1)
        assert camera.hand_frames == 0
        print('scene: preview received; hand inference calls = 0', flush=True)
        camera.set_hand_enabled(True)
        await wait_for(lambda: camera.hand_ack is True and camera.hand_frames > 0)
        assert camera.process.pid == owner and not camera.error
        print('conversation mode: hand inference active; same camera process', flush=True)
        camera.set_hand_enabled(False)
        await wait_for(lambda: camera.hand_ack is False)
        count = camera.hand_frames
        await asyncio.sleep(1)
        assert camera.hand_frames == count and camera.process.pid == owner and not camera.take_stop()
        print('scene restored: hand inference counter stopped; STOP queue empty', flush=True)
    finally:
        await asyncio.to_thread(camera.close)
    assert camera.process.poll() is not None and not camera.reader.is_alive()
    print('camera released; no frame or scene text saved', flush=True)


async def live_vlm():
    from websockets.asyncio.client import connect
    async with connect('ws://127.0.0.1:18768/ws', origin='http://127.0.0.1:18768') as socket:
        async def send(message):
            await socket.send(json.dumps(message))
        async def state_until(predicate, timeout=110):
            async with asyncio.timeout(timeout):
                while True:
                    state = json.loads(await socket.recv())
                    if state.get('type') == 'error':
                        raise RuntimeError('local app rejected diagnostic command')
                    if state.get('type') == 'state':
                        if state.get('analysis_error') or state.get('camera_status') == 'error':
                            raise RuntimeError('camera or inference diagnostic failed')
                        if predicate(state):
                            return state
        initial = await state_until(lambda s: True)
        assert initial['diagnostic'] and not initial['active'] and initial['camera_source'] == 'simulated'
        try:
            await send(dict(type='camera', source='real', index=0))
            await state_until(lambda s: s['analysis_phase'] == 'server')
            first = await state_until(lambda s: s.get('analysis_result') is not None)
            result = first['analysis_result']
            required = {'past','now','intent','attention','person_count','decision','reason','observed_at','latency_s','allowed'}
            assert required <= set(result) and first['camera_hand_frames'] == 0
            assert not first['active'] and not first['reminder_enabled'] and not first['save_raw']
            print(json.dumps(dict(first_auto_result=True, structured_fields=sorted(required),
                                  latency_s=round(result['latency_s'], 2), hand_inference_calls=0)), flush=True)
            await state_until(lambda s: s['analysis_phase'] == 'server')
            await send(dict(type='auto_analysis', enabled=False))
            await state_until(lambda s: s['analysis_phase'] == 'draining')
            last = await state_until(lambda s: s['analysis_phase'] == 'paused')
            assert last['analysis_completed_at'] == first['analysis_completed_at']
            assert last['analysis_stale'] and last['camera_hand_frames'] == 0
            print('second automatic request: pause drained HTTP; late result discarded', flush=True)
        finally:
            await send(dict(type='auto_analysis', enabled=False))
            await send(dict(type='camera', source='simulated', index=0))
            # Read directly: cleanup must not be interrupted by an earlier error.
            async with asyncio.timeout(15):
                while True:
                    state = json.loads(await socket.recv())
                    if state.get('type') == 'state' and state['camera_source'] == 'simulated':
                        break
            print('app left idle: camera OFF, automatic analysis paused, reminders OFF', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--live-vlm', action='store_true')
    args = parser.parse_args()
    asyncio.run(live_vlm() if args.live_vlm else camera_modes())
