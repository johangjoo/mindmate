"""실제 Tk → 카메라 어댑터 → 원격 클라이언트. 센서 입력과 HTTP 응답만 합성한다."""
from datetime import datetime, timedelta, timezone
import json
import time
import tkinter as tk
from unittest.mock import Mock

import pytest

from proactive_v1.agent import ProactiveAgent
from proactive_v1.future_tasks import FutureTaskMemory
from proactive_v2.remote_intent import RemoteVisualIntentProcess
from proactive_v2.tests.test_visual_intent_live import pixels
from proactive_v2.visual_intent_live import LiveIntentVoice
from proactive_v3.camera import B10FrameBuffer, CameraObserver
from proactive_v3.gui import ScorePanel


def test_observation_only_one_model_request_no_task_read_delivery_or_voice(monkeypatch, tmp_path):
    monkeypatch.setenv('MINDMATE_VLM_SERVER_URL', 'http://127.0.0.1')
    monkeypatch.setenv('MINDMATE_VLM_SERVER_TOKEN', 'fixture')
    forbidden = Mock(side_effect=AssertionError('관측 전용에서 Task/재생 경로 호출'))
    monkeypatch.setattr(FutureTaskMemory, 'retrieve', forbidden)
    monkeypatch.setattr(ProactiveAgent, 'confirm_delivery', forbidden)
    monkeypatch.setattr(LiveIntentVoice, 'play_output', forbidden)
    requests = []
    def http(_client, path, payload=None):
        if path == '/v1/status':
            return dict(protocol=1, decision_policy='score_v3')
        requests.append(payload)
        frames = payload['frames']
        raw = json.dumps(dict(past='sitting back', now='resting', attention='CASUAL',
                              intent='RESTING', decision='WAIT', reason='relaxed posture', score=.72))
        return dict(id=payload['id'], decision_policy='score_v3',
                    timestamps=[f['timestamp'] for f in frames], result=dict(raw=raw))
    monkeypatch.setattr(RemoteVisualIntentProcess, '_request', http)
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    root.withdraw()
    observer = CameraObserver()
    # 열린 센서 대신 세 시점의 프레임을 제공한다.
    monkeypatch.setattr(observer, 'start_camera', lambda: setattr(observer, '_camera_running', True))
    panel = ScorePanel(root, history_path=tmp_path / 'gui.sqlite3', camera_factory=lambda: observer)
    try:
        panel.tabs.select(panel.real_tab)
        root.update()
        panel.camera_button.invoke()
        panel.once_button.invoke()
        now = datetime.now(timezone.utc)
        buffer = B10FrameBuffer()
        for seconds in (-10, -5, 0):
            buffer.publish(pixels(), now + timedelta(seconds=seconds))
        observer._schedule(buffer, now)
        deadline = time.monotonic() + 3
        while observer.snapshot().busy and time.monotonic() < deadline:
            root.update()
            time.sleep(.005)
        panel.refresh_camera()
        assert panel.result is not None and panel.result.score == .72
        assert len(panel.sent_images) == len(panel.result.frames) == 3
        for level in ('high', 'low', 'medium'):
            panel.level.set(level)
        assert len(requests) == len(panel.history.get_children()) == 1
        assert panel.comparison.item('medium', 'values')[2] == '통과'
        assert panel.comparison.item('medium', 'values')[3] == '평가 안 함'
        forbidden.assert_not_called()
    finally:
        panel.close()
