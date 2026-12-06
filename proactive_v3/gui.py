"""모의 입력과 카메라 관측으로 세 가지 발화 강도를 비교하는 Tk 화면."""

import argparse
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
import math
from pathlib import Path
import sqlite3
import time
import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING
from uuid import uuid4

if __package__.startswith('mindmate.'):
    from ..proactive_v2.intent_protocol import SCORE_POLICIES
    from ..proactive_v2.score_policy import THRESHOLDS, evaluate
else:
    from proactive_v2.intent_protocol import SCORE_POLICIES
    from proactive_v2.score_policy import THRESHOLDS, evaluate
from .gui_history import HistoryStore, LIMIT, Record, default_history_path

if TYPE_CHECKING:
    from .camera import CameraObservation, CameraObserver, FailedObservation


LEVELS = {'low': '저', 'medium': '중', 'high': '고'}
GOOD, WAIT = '지금 말 걸어도 괜찮음', '지금은 기다렸으면 함'


def _clock(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime('%H:%M:%S.%f')[:-3]


def _stamp(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]


def _table(parent: tk.Misc, columns: list[tuple[str, str, int]], height: int) -> ttk.Treeview:
    table = ttk.Treeview(parent, columns=[key for key, _, _ in columns], show='headings', height=height)
    for key, title, width in columns:
        table.heading(key, text=title)
        table.column(key, width=width, minwidth=min(width, 40), anchor='center')
    return table


def _outcome(passed: bool | None, reason: str | None, camera: bool) -> tuple[str, str, str]:
    status = {True: '통과', False: '미통과', None: '판정 불가'}[passed]
    if camera:
        note = '관측 전용 · 음성 재생 없음'
        return status, '보류' if passed is None else '평가 안 함', f'{reason} · {note}' if reason else note
    if passed and reason is None:
        return status, '발화 후보', '—'
    return status, '대기' if reason == '점수 미달' else '보류', reason or '판정 불가'


class ScorePanel:
    def __init__(self, root: tk.Tk | tk.Toplevel, *, history_path: Path | None = None,
                 camera_factory: 'Callable[[], CameraObserver] | None' = None,
                 decision_policy: str = 'score_v3', device_command: str | None = None) -> None:
        self.root = root
        self.decision_policy = decision_policy
        self.device_command = device_command or f'python -m proactive_v3.device_runtime --policy {decision_policy}'
        self.camera_factory = camera_factory
        self.camera: 'CameraObserver | None' = None
        self.result: 'CameraObservation | None' = None
        self.failure: 'FailedObservation | None' = None
        self._last_result_id: str | None = None
        self._last_failure_id: str | None = None
        self._last_decision = '아직 없음'
        self._preview_data: bytes | None = None
        self._compact_preview = True
        self._frames_key: tuple = ()
        self.preview_image: tk.PhotoImage | None = None
        self.sent_images: list[tk.PhotoImage] = []
        self._timer: str | None = None
        self._closed = False
        self.records: dict[str, Record] = {}
        self.scenes: dict[str, 'CameraObservation | FailedObservation'] = {}
        self._rating_window: tk.Toplevel | None = None
        self.store: HistoryStore | None = None
        self.level = tk.StringVar(root, 'medium')
        self.score = tk.StringVar(root, '0.72')
        self.slider_value = tk.DoubleVar(root, 0.72)
        self.attention = tk.StringVar(root, 'CASUAL')
        self.speaking = tk.BooleanVar(root, False)
        self.dnd = tk.BooleanVar(root, False)
        self.has_task = tk.BooleanVar(root, True)
        self.description = tk.StringVar(root)
        self.camera_state = tk.StringVar(root, '카메라 꺼짐 · 모델 미연결')
        self.decision_time = tk.StringVar(root, '마지막 판정 시각  —')
        self.comparison_title = tk.StringVar(root)
        self.cli_hint = tk.StringVar(root)
        self.rating_target = tk.StringVar(root, '평가할 기록을 선택하세요.')
        self.storage_state = tk.StringVar(root)
        self._build()
        try:
            self.store = HistoryStore(history_path or default_history_path(decision_policy))
            for record in reversed(self.store.recent()):
                self._show_record(record)
        except (OSError, sqlite3.Error) as exc:
            self._storage_error(exc)
        for var in (self.level, self.score, self.attention, self.speaking, self.dnd, self.has_task):
            var.trace_add('write', self._render)
        self.tabs.bind('<<NotebookTabChanged>>', self._tab_changed)
        root.bind('<Configure>', self._size_changed, add='+')
        self.history.bind('<<TreeviewSelect>>', self._select_record)
        self.history.bind('<Double-1>', lambda event: self._open_scene(self.history.identify_row(event.y)))
        self._render()
        root.protocol('WM_DELETE_WINDOW', self.close)

    def _build(self) -> None:
        self.root.title(f'MindMate · 발화 강도 비교 · {self.decision_policy}')
        self.root.minsize(830, 650)
        outer = ttk.Frame(self.root, padding=(14, 8))
        outer.pack(fill='both', expand=True)
        self.storage_notice = ttk.Label(outer, textvariable=self.storage_state, foreground='#8c391e')
        ttk.Label(outer, text='발화 강도 비교', font=('맑은 고딕', 16, 'bold')).pack(anchor='w')
        self.tabs = ttk.Notebook(outer)
        self.tabs.pack(fill='x', pady=5)
        self.mock_tab = ttk.Frame(self.tabs, padding=10)
        self.real_tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(self.mock_tab, text='  모의 입력  ')
        self.tabs.add(self.real_tab, text='  실제 카메라 관측  ')
        self._build_mock()
        self._build_camera()
        self._build_comparison(outer)
        history = ttk.Frame(outer)
        history.pack(fill='both', expand=True)
        self._build_history(history)

    def _build_mock(self) -> None:
        frame = self.mock_tab
        ttk.Label(frame, text='개입 적합도 점수', font=('맑은 고딕', 11, 'bold')).pack(anchor='w')
        row = ttk.Frame(frame)
        row.pack(fill='x', pady=(3, 10))
        ttk.Label(row, text='0').pack(side='left')
        self.slider = ttk.Scale(row, from_=0., to=1., variable=self.slider_value,
                                command=lambda value: self.score.set(f'{float(value):.2f}'))
        self.slider.pack(side='left', fill='x', expand=True, padx=8)
        ttk.Label(row, text='1     정확한 값').pack(side='left')
        self.score_entry = ttk.Entry(row, textvariable=self.score, width=10)
        self.score_entry.pack(side='left', padx=6)
        row = ttk.Frame(frame)
        row.pack(fill='x', pady=5)
        ttk.Label(row, text='주의 상태 (attention)').pack(side='left', padx=(0, 5))
        ttk.Combobox(row, textvariable=self.attention, values=('CASUAL', 'FOCUSED', 'UNKNOWN'),
                     state='readonly', width=12).pack(side='left')
        self.speaking_check = ttk.Checkbutton(row, text='사용자 발화 중', variable=self.speaking)
        self.dnd_check = ttk.Checkbutton(row, text='방해 금지 (DND)', variable=self.dnd)
        self.task_check = ttk.Checkbutton(row, text='대기 Task 있음', variable=self.has_task)
        for button in (self.speaking_check, self.dnd_check, self.task_check):
            button.pack(side='left', padx=(12, 0))
        self.save_mock_button = ttk.Button(frame, text='모의 판정 기록', command=self._save_mock)
        self.save_mock_button.pack(anchor='w', pady=8)

    def _build_camera(self) -> None:
        controls = ttk.Frame(self.real_tab)
        controls.pack(fill='x')
        self.camera_button = ttk.Button(controls, text='카메라 시작', command=lambda: self._camera_action('start_camera'))
        self.once_button = ttk.Button(controls, text='1회 관측', state='disabled',
                                      command=lambda: self._camera_action('observe_once'))
        self.continuous_button = ttk.Button(controls, text='연속 관측 시작', state='disabled', command=self._toggle_continuous)
        for button in (self.camera_button, self.once_button, self.continuous_button):
            button.pack(side='left', padx=(0, 5))
        self.pin_button = ttk.Button(controls, text='이 판정 고정해 평가', state='disabled',
                                     command=self._pin_current)
        self.pin_button.pack(side='left', padx=(0, 6))
        ttk.Label(controls, text='관측 전용 · 음성 재생 없음 · 마이크 / 발화 기기 미연결').pack(side='left')
        ttk.Label(self.real_tab, textvariable=self.camera_state, wraplength=900).pack(anchor='w', pady=2)
        images = ttk.Frame(self.real_tab)
        images.pack(fill='x')
        live = ttk.LabelFrame(images, text='라이브 미리보기', padding=3)
        live.pack(side='left', fill='both', padx=(0, 8))
        self.preview = ttk.Label(live, text='카메라 시작 후 표시', anchor='center', width=26)
        self.preview.pack(fill='both', expand=True)
        self.frame_title = tk.StringVar(self.root, '모델에 보낸 프레임 · 촬영 시각')
        frame_label = ttk.Label(images, textvariable=self.frame_title)
        sent = ttk.LabelFrame(images, labelwidget=frame_label, padding=3)
        sent.pack(side='left', fill='both', expand=True)
        self.sent_frame = ttk.Frame(sent)
        self.sent_frame.pack(fill='both', expand=True)
        ttk.Label(self.sent_frame, text='보낸 프레임 없음').pack(anchor='w')
        ttk.Label(self.real_tab, textvariable=self.decision_time).pack(anchor='w', pady=(4, 0))
        self.description.set('카메라에서 1회 또는 연속 관측을 시작하세요.')
        ttk.Label(self.real_tab, textvariable=self.description, wraplength=880, justify='left').pack(anchor='w')

    def _build_comparison(self, parent: ttk.Frame) -> None:
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=(4, 2))
        ttk.Label(row, textvariable=self.comparison_title, font=('맑은 고딕', 11, 'bold')).pack(side='left')
        ttk.Label(row, text='선택 강도').pack(side='left', padx=(16, 5))
        for key, name in LEVELS.items():
            ttk.Radiobutton(row, text=name, value=key, variable=self.level).pack(side='left', padx=2)
        self.comparison = _table(parent, [('level', '강도', 75), ('threshold', '임계값 ≥', 90),
                                         ('passed', '점수 기준', 95), ('outcome', '최종 예상', 110),
                                         ('reason', '보류 / 대기 사유', 250), ('scene', '장면 판단', 95)], 3)
        self.comparison.configure(selectmode='none')
        self.comparison.tag_configure('selected', background='#d6eafb', foreground='#0b3b63')
        self.comparison.bind('<Configure>', self._fit_comparison)
        self.comparison.pack(fill='x')
        for key in LEVELS:
            self.comparison.insert('', 'end', iid=key)
        ttk.Label(parent, textvariable=self.cli_hint).pack(anchor='w', pady=(2, 5))

    def _build_history(self, parent: ttk.Frame) -> None:
        ttk.Label(parent, text=f'최근 판정 기록 · 최대 {LIMIT}개', font=('맑은 고딕', 11, 'bold')).pack(anchor='w')
        container = ttk.Frame(parent)
        self.history = _table(container, [
            ('time', '관측 시각', 158), ('source', '입력', 55), ('score', '점수', 55),
            ('attention', '주의 상태', 75), ('level', '선택 강도', 58), ('threshold', '임계값', 55),
            ('passed', '점수 기준', 66), ('outcome', '최종 예상', 70), ('reason', '보류 / 대기 사유', 118),
            ('rating', '사용자 평가', 152)], 4)
        self.history.configure(selectmode='browse')
        scrollbar = ttk.Scrollbar(container, command=self.history.yview)
        self.history.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        self.history.pack(side='left', fill='both', expand=True)
        row = ttk.Frame(parent)
        row.pack(side='bottom', anchor='w', pady=(3, 0))
        ttk.Label(parent, textvariable=self.rating_target).pack(side='bottom', anchor='w')
        container.pack(fill='both', expand=True, pady=3)
        self.good_button = ttk.Button(row, text=GOOD, state='disabled', command=lambda: self._rate(GOOD))
        self.wait_button = ttk.Button(row, text=WAIT, state='disabled', command=lambda: self._rate(WAIT))
        self.good_button.pack(side='left', padx=(0, 5))
        self.wait_button.pack(side='left')
        self.review_button = ttk.Button(row, text='선택 장면 보기', state='disabled',
                                        command=lambda: self._open_scene(self.history.selection()[0]))
        self.review_button.pack(side='left', padx=5)

    def _mock_score(self) -> float | None:
        try:
            score = float(self.score.get())
        except ValueError:
            return None
        return score if math.isfinite(score) and 0 <= score <= 1 else None

    def _fit_comparison(self, *_: object) -> None:
        width = self.comparison.winfo_width() - 2
        if width < 1:
            return
        widths = {'level': 70, 'threshold': 85, 'passed': 85, 'scene': 95, 'outcome': 105}
        visible = self.comparison['displaycolumns']
        remaining = width
        for key in visible:
            if key in widths:
                self.comparison.column(key, width=widths[key], stretch=False)
                remaining -= widths[key]
        self.comparison.column('reason', width=max(140, remaining), stretch=False)

    def _tab_changed(self, _event: tk.Event) -> None:
        mock = self.tabs.select() == str(self.mock_tab)
        if mock and self.camera is not None:
            self.refresh_camera()
            self._release_camera()
            self._preview_data = None
            self._show_preview()
            self.camera_state.set('카메라 꺼짐 · 다시 관측하려면 카메라를 시작하세요.')
            self.once_button.configure(state='disabled')
            self.continuous_button.configure(text='연속 관측 시작', state='disabled')
        self.tabs.configure(height=self.mock_tab.winfo_reqheight() if mock else 0)
        self._render()

    def _size_changed(self, event: tk.Event) -> None:
        if event.widget is self.root and self._compact_preview != (event.height < 745):
            self._compact_preview = event.height < 745
            if self._preview_data:
                self._show_preview()

    def _show_preview(self) -> None:
        data = self._preview_data
        self.preview_image = self._photo(data, 320, 105 if self._compact_preview else 180) if data else None
        self.preview.configure(image=self.preview_image or '', text='라이브 영상 없음', width=0)

    def _mock_block(self) -> str | None:
        if self.speaking.get():
            return '사용자 발화 중'
        if self.dnd.get():
            return '방해 금지 (DND)'
        if not self.has_task.get():
            return '대기 Task 없음'
        return None

    def _render(self, *_: object) -> None:
        mock = self.tabs.select() == str(self.mock_tab)
        selected = self.level.get()
        score = self._mock_score()
        self.save_mock_button.configure(state='normal' if score is not None else 'disabled')
        if score is not None:
            self.slider_value.set(score)
        attention, block = self.attention.get(), self._mock_block()
        if not mock:
            score = self.result.score if self.result else None
            attention = self.result.attention if self.result else ''
            block = self.result.quality_hold if self.result else None
        score_text = str(score) if score is not None else '—'
        source = '모의' if mock else '마지막 관측'
        self.comparison_title.set(f'{source} 점수 {score_text} · 세 강도 비교')
        self.cli_hint.set(f'실제 발화 시험 명령   {self.device_command} --proactive-level {selected}')
        fields = ('level', 'threshold', 'passed')
        self.comparison.configure(displaycolumns=fields + (() if mock else ('scene',)) + ('outcome', 'reason'))
        self.comparison.heading('outcome', text='최종 예상' if mock else '실제 발화 평가')
        self._fit_comparison()
        for key, name in LEVELS.items():
            if score is None:
                if not mock and self.failure:
                    cells = _outcome(None, self.failure.reason, camera=True)
                    scene = '보류'
                else:
                    cells = ('—', '대기', '0~1 사이의 숫자를 입력하세요.' if mock else '유효한 관측 대기')
                    scene = '—'
            else:
                decision = evaluate(score, attention, key, block_reason=block)
                cells = _outcome(decision.passed, decision.reason, camera=not mock)
                scene = _outcome(decision.passed, decision.reason, camera=False)[1]
            marker = '선택 · ' if key == selected else ''
            values = (marker + name, f'{THRESHOLDS[key]:.2f}', *cells)
            self.comparison.item(key, values=values if mock else (*values, scene),
                                 tags=('selected',) if key == selected else ())

    def _camera_action(self, action: str) -> None:
        if self.tabs.select() != str(self.real_tab) or (self.camera is None and action != 'start_camera'):
            return
        try:
            if self.camera is None:
                if self.camera_factory is None:
                    from .camera import CameraObserver
                    self.camera = CameraObserver(decision_policy=self.decision_policy)
                else:
                    self.camera = self.camera_factory()
            getattr(self.camera, action)()
            self.refresh_camera()
            if self._timer is None:
                self._timer = self.root.after(150, self._poll)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            self.camera_state.set(f'카메라 관측을 시작할 수 없습니다 · {exc}')

    def _toggle_continuous(self) -> None:
        running = self.camera and self.camera.snapshot().continuous
        self._camera_action('stop_continuous' if running else 'start_continuous')

    def _poll(self) -> None:
        self._timer = None
        if not self._closed and self.camera is not None:
            self.refresh_camera()
            self._timer = self.root.after(150, self._poll)

    def _photo(self, data: bytes, width: int, height: int) -> tk.PhotoImage:
        photo = tk.PhotoImage(master=self.root, data=data, format='PPM')
        scale = max(math.ceil(photo.width() / width), math.ceil(photo.height() / height), 1)
        return photo if scale == 1 else photo.subsample(scale)

    def refresh_camera(self) -> None:
        if self.camera is None:
            return
        state = self.camera.snapshot()
        self.camera_state.set(f'{state.camera_status} · {state.observation_status}')
        self.continuous_button.configure(text='연속 관측 중지' if state.continuous else '연속 관측 시작', state='normal')
        self.once_button.configure(state='disabled' if state.busy or state.continuous else 'normal')
        if self._preview_data is not state.preview:
            self._preview_data = state.preview
            self._show_preview()
        result = state.result or self.result
        failure = state.failed_observation or self.failure
        shown = result or failure
        frames = shown.frames if shown else state.frames
        frames_key = tuple(frame.timestamp for frame in frames)
        if frames_key != self._frames_key:
            self._frames_key = frames_key
            for widget in self.sent_frame.winfo_children():
                widget.destroy()
            self.sent_images.clear()
            for index, frame in enumerate(frames, start=1):
                photo = self._photo(frame.ppm, 146, 98) if frame.ppm else None
                if photo:
                    self.sent_images.append(photo)
                ttk.Label(self.sent_frame, image=photo or '', compound='top', text=f'{index} · {_clock(frame.timestamp)}',
                          anchor='center').pack(side='left', padx=2)
            if not frames:
                ttk.Label(self.sent_frame, text='보낸 프레임 없음').pack(anchor='w')
        previous = self.result, self.failure
        self.result, self.failure = result, failure
        self.pin_button.configure(state='normal' if result or failure else 'disabled')
        heading = '모델에 보낸 프레임'
        if result:
            heading = '마지막 성공 판정에 사용한 프레임'
        elif failure:
            heading = '보류 판정에 사용한 프레임'
        self.frame_title.set(heading + ' · 촬영 시각')
        if result is None:
            self.description.set(f'점수 — · 보류 · {failure.reason}' if failure else
                                 '유효한 모델 결과 대기 · 점수 — · 주의 상태 —')
        elif result.id != self._last_result_id:
            self._last_result_id = result.id
            self._last_decision = _stamp(result.decided_at)
            self.description.set(f'점수 {result.score}   ·   주의 상태 {result.attention}\n'
                                 f'과거  {result.past}   /   현재  {result.now}\n근거  {result.reason}')
            self.scenes[result.id] = result
            self._record(result.id, result.decided_at, '카메라', result.score, result.attention, result.quality_hold,
                         captured_at=result.frames[-1].timestamp)
        if failure is not None and failure.id != self._last_failure_id:
            self._last_failure_id = failure.id
            self.scenes[failure.id] = failure
            self._record(failure.id, failure.decided_at, '카메라', None, failure.attention, failure.reason,
                         captured_at=failure.frames[-1].timestamp)
        self.decision_time.set(f'마지막 성공 판정 시각  {self._last_decision}')
        if previous[0] is not result or previous[1] is not failure:
            self._render()

    def _save_mock(self) -> None:
        score = self._mock_score()
        if score is not None:
            now = time.time()
            self._record(uuid4().hex, now, '모의', score, self.attention.get(), self._mock_block(), captured_at=now)

    def _record(self, key: str, timestamp: float, source: str, score: float | None,
                attention: str, block: str | None, *, captured_at: float) -> None:
        level = self.level.get()
        decision = evaluate(score, attention, level, block_reason=block)
        reason = block if score is None and block else decision.reason
        record = Record(key, timestamp, source, score, attention, level, decision.threshold,
                        *_outcome(decision.passed, reason, camera=source == '카메라'), captured_at=captured_at)
        self._show_record(record)
        if self.store:
            try:
                self.store.add(record)
            except sqlite3.Error as exc:
                self._storage_error(exc)

    def _show_record(self, record: Record) -> None:
        self.records[record.id] = record
        score_text = str(record.score) if record.score is not None else '—'
        when = _stamp(record.captured_at) if record.captured_at is not None else '시각 미기록'
        values = (when, record.source, score_text, record.attention,
                  LEVELS[record.level], f'{record.threshold:.2f}', record.passed, record.outcome,
                  record.reason, record.rating or '—')
        self.history.insert('', 0, iid=record.id, values=values)
        rows = self.history.get_children()
        if len(rows) > LIMIT:
            self.history.delete(rows[-1])
            del self.records[rows[-1]]
            self.scenes.pop(rows[-1], None)
            self._select_record()

    def _select_record(self, *_: object) -> None:
        selection = self.history.selection()
        state = 'normal' if selection else 'disabled'
        for button in (self.good_button, self.wait_button):
            button.configure(state=state)
        self.review_button.configure(state='normal' if selection and selection[0] in self.scenes else 'disabled')
        if selection:
            item = self.records[selection[0]]
            when = _stamp(item.captured_at) if item.captured_at is not None else '시각 미기록'
            source = '촬영' if item.source == '카메라' else '입력'
            self.rating_target.set(f'평가 대상  {item.source} · ID {item.id}\n'
                                   f'{source}  {when} · 판정  {_stamp(item.timestamp)}'
                                   + (f' · {item.reason}' if item.reason != '—' else ''))
        else:
            self.rating_target.set('평가할 기록을 선택하세요.')

    def _rate(self, value: str) -> None:
        selection = self.history.selection()
        if not selection:
            return
        self._rate_record(selection[0], value)

    def _rate_record(self, key: str, value: str) -> None:
        if key not in self.records:
            self.storage_state.set('평가 대상이 최근 기록 100개 범위를 벗어났습니다.')
            self.storage_notice.pack(side='bottom', anchor='w', before=self.tabs)
            return
        self.records[key] = replace(self.records[key], rating=value)
        self.history.set(key, 'rating', value)
        if self.store:
            try:
                self.store.rate(key, value)
            except sqlite3.Error as exc:
                self._storage_error(exc)

    def _pin_current(self) -> None:
        scene = self.result or self.failure
        if scene:
            self._open_scene(scene.id)

    def _open_scene(self, key: str) -> None:
        scene = self.scenes.get(key)
        if scene is None:
            return
        self.history.selection_set(key)
        self.history.see(key)
        if self._rating_window and self._rating_window.winfo_exists():
            self._rating_window.destroy()
        window = self._rating_window = tk.Toplevel(self.root)
        window.title('선택한 장면 평가')
        window.transient(self.root)
        panel = ttk.Frame(window, padding=12)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text=f'{_stamp(scene.decided_at)} · ID {key}').pack(anchor='w')
        frames = ttk.Frame(panel)
        frames.pack(anchor='w', pady=6)
        for frame in scene.frames:
            photo = self._photo(frame.ppm, 146, 98)
            label = ttk.Label(frames, image=photo, text=_clock(frame.timestamp), compound='top')
            label.image = photo
            label.pack(side='left', padx=(0, 5))
        item = self.records[key]
        if scene.score is None:
            details = f'점수 — · 판정 불가 · 보류\n{scene.reason}'
        else:
            details = (f'점수 {scene.score} · {scene.attention} · {item.passed}\n'
                       f'과거  {scene.past}\n현재  {scene.now}\n근거  {scene.reason}')
        ttk.Label(panel, wraplength=530, text=f'기록 강도 {LEVELS[item.level]} (≥ {item.threshold:.2f})\n'
                  f'{details}').pack(anchor='w')
        buttons = ttk.Frame(panel)
        buttons.pack(anchor='w', pady=(6, 0))

        def rate(value: str) -> None:
            self._rate_record(key, value)
            window.destroy()

        for value in (GOOD, WAIT):
            ttk.Button(buttons, text=value, command=lambda value=value: rate(value)).pack(side='left', padx=(0, 5))

    def _storage_error(self, exc: Exception) -> None:
        if self.store:
            self.store.close()
            self.store = None
        self.storage_state.set(f'기록 저장소를 사용할 수 없어 이번 실행 동안만 보관합니다 · {exc}')
        self.storage_notice.pack(side='bottom', anchor='w', before=self.tabs)

    def _release_camera(self) -> None:
        if self._timer:
            self.root.after_cancel(self._timer)
            self._timer = None
        if self.camera:
            self.camera.close()
            self.camera = None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._release_camera()
        if self.store:
            self.store.close()
        self.root.destroy()


def main(*, fixed_policy: str | None = None, device_command: str | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', choices=(fixed_policy,) if fixed_policy else SCORE_POLICIES,
                        default=fixed_policy or 'score_v3')
    args = parser.parse_args()
    root = tk.Tk()
    ScorePanel(root, decision_policy=args.policy, device_command=device_command)
    root.mainloop()


if __name__ == '__main__':
    main()
