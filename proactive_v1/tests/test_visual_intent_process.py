from datetime import datetime,timedelta,timezone
import numpy as np
import pytest


def test_b10_buffer_uses_exact_history_and_invalid_frames_clear_window():
    from proactive_v1.visual_intent_process import B10FrameBuffer
    t=datetime(2026,10,27,tzinfo=timezone.utc);buffer=B10FrameBuffer()
    image=np.zeros((3,4,3),dtype=np.uint8)
    for second in range(11):buffer.publish(image,t+timedelta(seconds=second))
    image[:]=255
    frames=buffer.latest(t+timedelta(seconds=10))
    assert [f['timestamp']-t.timestamp() for f in frames]==[0,5,10]
    assert all(not f['image'].any() for f in frames)
    assert buffer.latest(t+timedelta(seconds=13)) is None
    buffer.publish(None,t+timedelta(seconds=11))
    assert buffer.latest(t+timedelta(seconds=11)) is None


def test_coordinator_passes_one_call_and_clears_candidate_on_worker_failure():
    from proactive_v1.visual_intent_process import VisualIntentCoordinator
    from proactive_v1.tests.test_visual_intent_bridge import bridge,RAW,NOW
    class Worker:
        calls=0
        def infer(self,frames):
            self.calls+=1
            if self.calls==2:raise RuntimeError('model failed')
            return dict(raw=RAW,error=None,issues=[],latency_s=1)
    item=bridge();worker=Worker();coord=VisualIntentCoordinator(worker,item)
    frames=[dict(timestamp=(NOW+timedelta(seconds=s)).timestamp(),image=None) for s in (-10,-5,0)]
    item.clock.advance(.1)
    assert coord.analyze(frames)['raw']==RAW and worker.calls==1
    with pytest.raises(RuntimeError):coord.analyze(frames)
    assert item.latest() is None and item.model_ready is False


def test_shared_30fps_camera_retains_ten_seconds_without_storing_every_frame():
    from proactive_v1.visual_intent_process import B10FrameBuffer
    t=datetime(2026,10,27,tzinfo=timezone.utc);buffer=B10FrameBuffer()
    for i in range(451):buffer.publish(np.zeros((2,2,3),dtype=np.uint8),t+timedelta(seconds=i/30))
    assert buffer.latest(t+timedelta(seconds=15)) is not None
    assert len(buffer.frames)<=64


def test_worker_allows_bounded_optimization_but_keeps_nf4():
    from dataclasses import replace
    from proactive_v1.vlm_config import VLMSettings
    from proactive_v1.visual_intent_process import VisualIntentProcess
    config=replace(VLMSettings(),max_pixels=262144,max_new_tokens=640)
    assert VisualIntentProcess(config).settings==config
    assert VisualIntentProcess(replace(config,max_pixels=196608,max_new_tokens=160)).settings.max_new_tokens==160
    for changed in (replace(config,quantization='none'),replace(config,max_pixels=32768),replace(config,max_new_tokens=32)):
        with pytest.raises(ValueError,match='Visual Intent requires'):
            VisualIntentProcess(changed)
