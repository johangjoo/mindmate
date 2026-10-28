"""최신 프레임만 유지하고 기술적 불량 입력을 거부하는 경계 시험."""
from datetime import timedelta
from dataclasses import replace
import json
import threading
from unittest.mock import Mock
import numpy as np

from proactive_v1.frame_quality import QualityGuard
from proactive_v1.vlm_frames import LatestFrame
from proactive_v1.vlm_config import VLMSettings
from proactive_v1.tests.test_vlm_context import NOW


def test_replaces_instead_of_queuing_and_copies_frame():
    mailbox = LatestFrame(VLMSettings(), QualityGuard(freeze_s=3))
    image = np.random.default_rng(5).integers(0, 255, (48, 64, 3), dtype=np.uint8)
    assert mailbox.publish(image, NOW)
    image[:] = 0
    assert mailbox.latest(NOW)[0].mean() > 20
    for second in range(1, 10):
        frame = np.random.default_rng(second).integers(0, 255, (48, 64, 3), dtype=np.uint8)
        assert mailbox.publish(frame, NOW + timedelta(seconds=second))
    assert mailbox.latest(NOW + timedelta(seconds=9))[1] == NOW + timedelta(seconds=9)
    assert mailbox.latest(NOW + timedelta(seconds=12)) is None


def test_blank_icon_frozen_and_failed_frames_invalidate_latest():
    image = np.random.default_rng(9).integers(0, 255, (48, 64, 3), dtype=np.uint8)
    mailbox = LatestFrame(VLMSettings(), QualityGuard(reference=image))
    assert not mailbox.publish(image, NOW)
    assert mailbox.latest(NOW) is None
    assert not mailbox.publish(np.zeros_like(image), NOW + timedelta(seconds=1))
    assert not mailbox.publish(None, NOW + timedelta(seconds=2))
    mailbox = LatestFrame(VLMSettings(), QualityGuard())
    assert mailbox.publish(image, NOW)
    assert not mailbox.publish(image, NOW + timedelta(seconds=4))
    assert mailbox.latest(NOW + timedelta(seconds=4)) is None


def test_out_of_order_publish_does_not_replace_newer_frame():
    mailbox = LatestFrame(VLMSettings(), QualityGuard())
    image = np.random.default_rng(1).integers(0, 255, (48, 64, 3), dtype=np.uint8)
    mailbox.publish(image, NOW + timedelta(seconds=1))
    assert not mailbox.publish(image, NOW)
    assert mailbox.latest(NOW + timedelta(seconds=1))[1] == NOW + timedelta(seconds=1)


def test_slow_worker_skips_all_intermediate_requests():
    from proactive_v1.tests.test_vlm_service import service
    from proactive_v1.tests.test_vlm_context import observation
    from proactive_v1.models import jsonable
    item = service(settings=replace(VLMSettings(), enabled=True, inference_interval_seconds=.01,
                                    camera_interval_seconds=.001))
    entered, release, second = threading.Event(), threading.Event(), threading.Event()
    seen = []
    raw = json.dumps(jsonable(observation()))
    def infer(frame):
        seen.append(int(frame[0, 0, 0]))
        if len(seen) == 1:
            entered.set()
            assert release.wait(2)
        else:
            second.set()
        return {'raw': raw, 'latency_s': 0}
    item.worker = Mock(metadata={})
    item.worker.infer.side_effect = infer
    image = np.random.default_rng(8).integers(0, 255, (48, 64, 3), dtype=np.uint8)
    image[0, 0, 0] = 0
    item.publish_frame(image, NOW)
    thread = threading.Thread(target=item._vlm_loop)
    thread.start()
    try:
        assert entered.wait(2)
        for index in range(1, 10):
            item.clock._now = NOW + timedelta(seconds=index)
            image[0, 0, 0] = index
            item.publish_frame(image, item.clock.now())
        release.set()
        assert second.wait(2)
    finally:
        item.stop.set()
        release.set()
        thread.join(3)
        item.close()
    assert seen == [0, 9]
    assert not thread.is_alive()
