from dataclasses import dataclass
from datetime import datetime
import sqlite3
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk

import pytest

from proactive_v3.gui import ScorePanel


@dataclass
class FakeCamera:
    starts: int = 0
    requests: int = 0
    continuous: bool = False
    closed: bool = False
    result: object = None
    failed_observation: object = None

    def start_camera(self):
        self.starts += 1

    def observe_once(self):
        self.requests += 1

    def start_continuous(self):
        self.continuous = True

    def stop_continuous(self):
        self.continuous = False

    def close(self):
        self.closed = True

    def snapshot(self):
        return SimpleNamespace(camera_status='카메라 준비', observation_status='관측 중',
                               busy=False, continuous=self.continuous, preview=None,
                               frames=self.result.frames if self.result else (), result=self.result,
                               failed_observation=self.failed_observation)


def observation(name, timestamp):
    frames = tuple(SimpleNamespace(timestamp=timestamp - offset, ppm=b'P6\n1 1\n255\n\x00\x00\x00')
                   for offset in (10, 5, 0))
    return SimpleNamespace(id=name, decided_at=timestamp, frames=frames, score=0.72,
                           attention='CASUAL', past='책을 덮음', now='휴식', reason='주변을 살펴봄', quality_hold=None)


@pytest.fixture(scope='module')
def desktop():
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if 'display' in str(exc).lower():
            pytest.skip(f'Tk 화면을 사용할 수 없음: {exc}')
        raise
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def panel(tmp_path, desktop):
    root = tk.Toplevel(desktop)
    root.withdraw()
    camera = FakeCamera()
    view = ScorePanel(root, history_path=tmp_path / 'history.sqlite3', camera_factory=lambda: camera)
    root.update()
    yield view, camera
    view.close()


def test_mock_controls_change_all_three_levels_without_devices(panel):
    view, camera = panel
    assert view.camera is None
    assert 'scene' not in view.comparison['displaycolumns']
    assert [view.comparison.item(key, 'values')[3] for key in ('low', 'medium', 'high')] == [
        '대기', '발화 후보', '발화 후보']
    view.speaking_check.invoke()
    assert view.comparison.item('medium', 'values')[2:] == ('통과', '보류', '사용자 발화 중')
    view.speaking_check.invoke()
    view.score_entry.delete(0, 'end')
    view.score_entry.insert(0, '0.6999')
    assert view.comparison.item('medium', 'values')[2] == '미통과'
    view.score_entry.delete(0, 'end')
    view.score_entry.insert(0, '0.70')
    assert view.comparison.item('medium', 'values')[2] == '통과'
    view.score_entry.delete(0, 'end')
    view.score_entry.insert(0, 'NaN')
    assert view.comparison.item('medium', 'values')[3] != '발화 후보'
    assert view.save_mock_button.instate(['disabled'])
    view.slider.set(0.72)
    view.attention.set('FOCUSED')
    assert view.comparison.item('high', 'values')[4] == '집중 중'
    view.attention.set('CASUAL')
    view.dnd_check.invoke()
    assert '방해 금지' in view.comparison.item('high', 'values')[4]
    view.dnd_check.invoke()
    view.task_check.invoke()
    assert 'Task 없음' in view.comparison.item('high', 'values')[4]
    assert camera.starts == camera.requests == 0


def test_v35_panel_passes_policy_to_camera_and_device_hint(tmp_path, desktop, monkeypatch):
    from unittest.mock import Mock
    from proactive_v3 import camera
    from proactive_v3.gui_history import default_history_path
    factory = Mock(return_value=FakeCamera())
    monkeypatch.setattr(camera, 'CameraObserver', factory)
    root = tk.Toplevel(desktop)
    root.withdraw()
    view = ScorePanel(root, history_path=tmp_path / 'v35.sqlite3', decision_policy='score_v3_5')
    try:
        view.tabs.select(view.real_tab)
        root.update()
        view.camera_button.invoke()
        factory.assert_called_once_with(decision_policy='score_v3_5')
        assert '--policy score_v3_5' in view.cli_hint.get()
        assert default_history_path('score_v3_5') != default_history_path()
    finally:
        view.close()


def test_folder_gui_displays_device_command_usable_outside_repository(tmp_path, desktop, monkeypatch):
    import os
    from pathlib import Path
    import runpy
    import subprocess
    import sys
    from proactive_v3 import gui

    root = tk.Toplevel(desktop)
    root.withdraw()
    views = []

    def open_panel(root, **kwargs):
        views.append(ScorePanel(root, history_path=tmp_path / 'history.sqlite3', **kwargs))

    monkeypatch.setattr(gui.tk, 'Tk', lambda: root)
    monkeypatch.setattr(root, 'mainloop', lambda: None)
    monkeypatch.setattr(gui, 'ScorePanel', open_panel)
    launcher = Path(__file__).resolve().parents[2] / 'v3.5' / 'run.py'
    monkeypatch.setattr(sys, 'argv', [str(launcher), 'gui'])
    monkeypatch.chdir(launcher.parent)
    runpy.run_path(str(launcher), run_name='__main__')
    view, = views
    try:
        view.level.set('high')
        command = view.cli_hint.get().split('시험 명령', 1)[1].strip()
        assert '--proactive-level high' in command
        shell = ['powershell', '-NoProfile', '-Command'] if os.name == 'nt' else ['sh', '-c']
        result = subprocess.run([*shell, command + ' --help'], cwd=tmp_path, capture_output=True, timeout=10)
        assert result.returncode == 0 and b'--policy {score_v3_5}' in result.stdout
    finally:
        view.close()


def test_camera_results_ratings_and_level_changes(panel):
    view, camera = panel
    view.tabs.select(view.real_tab)
    view.root.update()
    assert view.camera is None
    view.camera_button.invoke()
    view.once_button.invoke()
    assert camera.starts == camera.requests == 1
    camera.result = observation('scene-a', 1000.)
    view.refresh_camera()
    assert '책을 덮음' in view.description.get()
    assert '휴식' in view.description.get()
    assert '주변을 살펴봄' in view.description.get()
    assert len(view.sent_images) == 3
    assert view.comparison.item('medium', 'values')[2:5] == ('통과', '평가 안 함', '관측 전용 · 음성 재생 없음')
    assert [view.comparison.set(key, 'scene') for key in ('low', 'medium', 'high')] == ['대기', '발화 후보', '발화 후보']
    assert view.comparison['displaycolumns'] == ('level', 'threshold', 'passed', 'scene', 'outcome', 'reason')
    view.level.set('high')
    assert camera.requests == 1
    assert view.comparison.item('high', 'tags') == ('selected',)
    assert view.history.get_children() == ('scene-a',)
    view.continuous_button.invoke()
    assert camera.continuous
    view.continuous_button.invoke()
    assert not camera.continuous
    view.pin_button.invoke()
    dialog = view._rating_window
    camera.result = observation('scene-b', 1004.)
    camera.result.quality_hold = '관측 설명 길이 오류'
    view.refresh_camera()
    assert '관측 설명 길이 오류' in view.comparison.item('medium', 'values')[4]
    assert view.comparison.set('medium', 'scene') == '보류'
    assert view.history.item('scene-b', 'values')[7] == '평가 안 함'
    view.history.selection_set('scene-b')
    view.root.update()
    buttons = dialog.winfo_children()[0].winfo_children()[-1]
    good, _ = buttons.winfo_children()
    assert isinstance(good, ttk.Button)
    good.invoke()
    assert view.history.item('scene-a', 'values')[-1] == '지금 말 걸어도 괜찮음'
    assert view.history.item('scene-b', 'values')[-1] == '—'
    assert 'scene-b' in view.rating_target.get()
    camera.result = None
    view.refresh_camera()
    assert view.comparison.item('high', 'values')[3] != '발화 후보'
    assert view.history.get_children() == ('scene-b', 'scene-a')
    view.close()
    assert camera.closed


def test_mock_record_and_rating_survive_restart(panel, tmp_path, desktop):
    view, _ = panel
    view.save_mock_button.invoke()
    record, = view.history.get_children()
    view.history.selection_set(record)
    view.root.update()
    view.wait_button.invoke()
    view.close()
    root = tk.Toplevel(desktop)
    root.withdraw()
    reopened = ScorePanel(root, history_path=tmp_path / 'history.sqlite3')
    try:
        assert reopened.history.item(record, 'values')[1] == '모의'
        assert reopened.history.item(record, 'values')[-1] == '지금은 기다렸으면 함'
    finally:
        reopened.close()


@pytest.mark.parametrize('mode', ['once', 'continuous'])
def test_switch_to_mock_closes_camera_and_cancels_poll_until_explicit_restart(panel, mode):
    view, camera = panel
    view.tabs.select(view.real_tab)
    view.root.update()
    view.camera_button.invoke()
    camera.result = observation('cached', 2100.)
    view.refresh_camera()
    view.history.selection_set('cached')
    view.root.update()
    view.good_button.invoke()
    (view.once_button if mode == 'once' else view.continuous_button).invoke()
    scheduled = view._timer
    assert scheduled in view.root.tk.call('after', 'info')
    view.tabs.select(view.mock_tab)
    view.root.update()
    assert camera.closed and view.camera is None
    assert view._timer is None and scheduled not in view.root.tk.call('after', 'info')
    fresh = FakeCamera()
    view.camera_factory = lambda: fresh
    view.tabs.select(view.real_tab)
    view.root.update()
    assert view.camera is None and view._timer is None
    assert view.once_button.instate(['disabled']) and view.continuous_button.instate(['disabled'])
    view.level.set('high')
    assert fresh.starts == fresh.requests == 0
    assert view.comparison.set('high', 'scene') == '발화 후보'
    view.camera_button.invoke()
    assert view.camera is fresh and fresh.starts == 1 and fresh.requests == 0
    assert view.history.get_children() == ('cached',)
    assert view.history.set('cached', 'rating') == '지금 말 걸어도 괜찮음'
    assert view.result.id == 'cached' and len(view.sent_images) == 3


def test_invalid_model_reply_records_one_hold_without_replacing_last_success(panel):
    view, camera = panel
    view.tabs.select(view.real_tab)
    view.root.update()
    view.camera_button.invoke()
    camera.result = observation('valid', 1000.)
    view.refresh_camera()
    camera.failed_observation = SimpleNamespace(id='invalid', decided_at=1111., frames=camera.result.frames,
                                               reason='모델 점수 누락', score=None, attention='평가 안 함')
    view.refresh_camera()
    view.refresh_camera()
    assert view.history.get_children() == ('invalid', 'valid')
    failed = view.history.item('invalid', 'values')
    assert failed[2] == '—' and failed[6:8] == ('판정 불가', '보류')
    assert '모델 점수 누락' in failed[8]
    stored_failure = view.store.recent()[0]
    assert (stored_failure.captured_at, stored_failure.timestamp) == (1000., 1111.)
    assert view.comparison.item('medium', 'values')[2] == '통과'
    view.history.selection_set('invalid')
    view.root.update()
    for stamp in (1000., 1111.):
        assert datetime.fromtimestamp(stamp).strftime('%H:%M:%S') in view.rating_target.get()
    assert datetime.fromtimestamp(1000.).strftime('%H:%M:%S') in failed[0]
    view.review_button.invoke()
    assert view._rating_window.winfo_exists()
    view.wait_button.invoke()
    assert view.store.recent()[0].rating == '지금은 기다렸으면 함'


@pytest.mark.parametrize('attention,reason', [('FOCUSED', '집중 중'), ('UNKNOWN', '활동 식별 불가')])
def test_camera_scene_blocks_with_passing_score(panel, attention, reason):
    view, camera = panel
    view.tabs.select(view.real_tab)
    view.root.update()
    view.camera_button.invoke()
    camera.result = observation('one', 1300.)
    camera.result.attention = attention
    view.refresh_camera()
    assert view.comparison.set('medium', 'passed') == '통과'
    assert view.comparison.set('medium', 'scene') == '보류'
    assert reason in view.comparison.set('medium', 'reason')
    assert view.comparison.set('medium', 'outcome') == '평가 안 함'


def test_previous_history_without_capture_timestamp_migrates(tmp_path, desktop):
    file = tmp_path / 'old.sqlite3'
    db = sqlite3.connect(file)
    with db:
        db.execute('''CREATE TABLE observations (id TEXT PRIMARY KEY, timestamp REAL, source TEXT, score REAL,
            attention TEXT, level TEXT, threshold REAL, passed TEXT, outcome TEXT, reason TEXT, rating TEXT)''')
        for source in ('카메라', '모의'):
            db.execute('INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                       (source, 1000., source, .72, 'CASUAL', 'medium', .7, '통과', '평가 안 함', '—', ''))
    db.close()
    root = tk.Toplevel(desktop)
    root.withdraw()
    view = ScorePanel(root, history_path=file)
    try:
        assert view.records['카메라'].captured_at is None
        assert view.history.set('카메라', 'time') == '시각 미기록'
        assert view.records['모의'].captured_at == 1000.
        view.save_mock_button.invoke()
        latest = view.store.recent()[0]
        assert latest.timestamp == latest.captured_at
    finally:
        view.close()


def test_pruning_releases_expired_selection(panel):
    view, _ = panel
    view.save_mock_button.invoke()
    first, = view.history.get_children()
    view.history.selection_set(first)
    for _ in range(100):
        view.save_mock_button.invoke()
    assert len(view.history.get_children()) == len(view.store.recent()) == 100
    assert first not in view.records
    assert view.good_button.instate(['disabled'])


def test_unwritable_history_keeps_mock_and_rating_usable(desktop, tmp_path):
    file = tmp_path / 'not-a-directory'
    file.touch()
    root = tk.Toplevel(desktop)
    root.withdraw()
    view = ScorePanel(root, history_path=file / 'history.sqlite3')
    try:
        view.save_mock_button.invoke()
        record, = view.history.get_children()
        view.history.selection_set(record)
        root.update()
        view.good_button.invoke()
        assert '이번 실행 동안' in view.storage_state.get()
        assert view.history.item(record, 'values')[-1] == '지금 말 걸어도 괜찮음'
    finally:
        view.close()
