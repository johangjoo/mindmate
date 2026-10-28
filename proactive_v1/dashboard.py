"""실시간 관측과 저장 기록을 표시하는 Tk 화면. 인식/판단 로직은 기존 Agent에 둔다."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
from queue import Empty, Full
import time
from typing import Any, Callable

from .dashboard_data import DecisionHistory, HistoryWorker, ROOT, display_value, history_values, local_time, permission_display
from .models import jsonable


FILTER_LABELS = {'전체 판단': 'all', '허용 질문': 'questions', 'YES/NO 응답 있음': 'labelled', '특징 2.0': 'schema2', '몸·움직임 특징 3.0': 'schema3', '상체·전환 특징 4.0': 'schema4'}
COLORS = {'YES': '#15803d', 'NO': '#b91c1c', 'UNKNOWN': '#b45309'}


class ProactiveDashboard:
    """GUI는 주 thread에서만 갱신한다. DB/파일 I/O는 HistoryWorker가 맡는다."""

    def __init__(self, db_path: str | Path, *, live: bool = False, threshold: float = .015,
                 on_close: Callable[[], None] | None = None,
                 on_permission: Callable[[str, str, datetime], dict[str, Any]] | None = None) -> None:
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.history = DecisionHistory(db_path)
        self.live, self.threshold, self.on_close = live, threshold, on_close
        self.on_permission = on_permission
        self._answer_probe_id = None
        self._answer_deadline = None
        self._answer_future = None
        self._submitted_probe_id = None
        self._answer_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ButtonAnswer')
        self.closed = False
        self.selected_id = None
        self.before_rowid = self.next_before_rowid = None
        self.filter_name = 'all'
        self._rows: dict[str, dict[str, Any]] = {}
        self._detail_text = ''
        self._latest = None
        self._last_paint = 0.0
        self._last_graph_record = None
        self._rms_history: deque[tuple[float, float | None]] = deque(maxlen=150)
        self.last_export = None
        self.tuning_panel = None
        try:
            self.window = tk.Tk()
        except tk.TclError:
            raise RuntimeError('GUI를 열 수 없습니다. Windows 데스크톱/Tk 환경을 확인하세요.') from None
        self.window.title('MindMate — 실시간 판단 · 저장 데이터')
        width = min(1160, self.window.winfo_screenwidth() - 60)
        height = min(850, self.window.winfo_screenheight() - 80)
        self.window.geometry(f'{width}x{height}')
        self.window.minsize(min(960, width), min(680, height))
        self.window.configure(bg='#f1f5f9')
        style = ttk.Style(self.window)
        style.theme_use('clam')
        style.configure('.', font=('맑은 고딕', 10))
        style.configure('Treeview', rowheight=26)
        style.configure('Treeview.Heading', font=('맑은 고딕', 10, 'bold'))
        self._build()
        self.worker = HistoryWorker(self.history)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self._poll_after_id = self.window.after(100, self._poll)

    def _label(self, parent: Any, text: str, *, size: int = 10, bold: bool = False, **kwargs: Any) -> Any:
        return self.tk.Label(parent, text=text, font=('맑은 고딕', size, 'bold' if bold else 'normal'),
                             bg=parent.cget('bg'), fg='#0f172a', **kwargs)

    def _build(self) -> None:
        tk, ttk = self.tk, self.ttk
        header = tk.Frame(self.window, bg='#f1f5f9')
        header.pack(fill='x', padx=16, pady=(10, 5))
        self._label(header, 'MindMate · 상황 관측과 개입 판단', size=16, bold=True).pack(side='left')
        ttk.Button(header, text='YES/NO 개인화 · 수집 설정', command=self.open_tuning).pack(side='right')
        self._label(header, '실시간 장치 연결' if self.live else '장치/API 사용 없음').pack(side='right', padx=8)

        top = tk.Frame(self.window, bg='#f1f5f9')
        top.pack(fill='x', padx=16)
        camera = tk.Frame(top, bg='white', padx=8, pady=8)
        camera.pack(side='left', anchor='n', padx=(0, 12))
        self._label(camera, '초록 = 얼굴 · 주황 = 몸 검출', bold=True).pack(anchor='w')
        self.image_label = self._label(camera, '저장 기록 화면에서는 카메라를 열지 않습니다.\n실시간 실행은 --live --preview를 사용하세요.', width=39, height=12)
        self.image_label.pack(pady=4)
        self.camera_status = self._label(camera, '얼굴 미검출은 부재가 아니라 UNKNOWN입니다.')
        self.camera_status.pack(anchor='w')
        self.response_status = self._label(camera, '최근 질문: 없음\n0.5초는 화면 갱신 주기입니다.', anchor='w', justify='left', wraplength=315)
        self.response_status.pack(fill='x', pady=(5, 0))

        metrics = tk.Frame(top, bg='white', padx=12, pady=8)
        metrics.pack(side='left', fill='both', expand=True)
        self.measurement_source = self._label(metrics, '관측을 기다리고 있습니다.', anchor='w')
        self.measurement_source.pack(fill='x')
        grid = tk.Frame(metrics, bg='white')
        grid.pack(fill='x')
        self.fields = {}
        definitions = [('vad', '말소리 활동 (VAD)'), ('rms', '소리 크기 RMS'), ('dbfs', '소리 크기 dBFS'),
                       ('loud', '큰 소리 차단'), ('vad_ratio', '최근 VAD 비율'), ('loud_ratio', '최근 큰 소리 비율'),
                       ('silence', 'VAD 비활성 지속'), ('quiet_sound', '작은 소리 지속'), ('mean_rms', '평균 RMS / 분석 구간')]
        for index, (key, title) in enumerate(definitions):
            row, column = divmod(index, 3)
            grid.columnconfigure(column, weight=1)
            cell = tk.Frame(grid, bg='white', padx=5, pady=2)
            cell.grid(row=row, column=column, sticky='ew')
            self._label(cell, title, size=9, anchor='w').pack(fill='x')
            value = self._label(cell, 'UNKNOWN', size=13, bold=True, anchor='w')
            value.pack(fill='x')
            self.fields[key] = value
        self.prediction = self._label(metrics, 'UNKNOWN', size=14, bold=True, anchor='w')
        self.prediction.pack(fill='x', pady=(4, 0))
        self.reason = self._label(metrics, '판단 이유가 여기에 표시됩니다.', anchor='w', justify='left', wraplength=650)
        self.reason.pack(fill='x')
        self.reason.bind('<Configure>', lambda event: self.reason.configure(wraplength=max(100, event.width - 10)))
        self.graph = tk.Canvas(metrics, height=65, bg='#f8fafc', highlightthickness=0)
        self.graph.pack(fill='x', pady=(4, 0))
        answers = ttk.Frame(metrics)
        answers.pack(fill='x')
        self.answer_yes = ttk.Button(answers, text='YES · 지금 괜찮아요', state='disabled', command=lambda: self._answer('YES'))
        self.answer_no = ttk.Button(answers, text='NO · 지금은 어려워요', state='disabled', command=lambda: self._answer('NO'))
        self.answer_yes.pack(side='left', padx=(0, 3), pady=4)
        self.answer_no.pack(side='left', pady=4)
        self.answer_result = self._label(metrics, '질문이 끝나면 버튼으로도 답할 수 있습니다.' if self.on_permission else
                                        '저장 기록 화면에서는 응답할 수 없습니다. 실시간 화면을 실행하세요.', size=9, anchor='w', wraplength=620)
        self.answer_result.pack(fill='x')

        self.action = self._label(self.window, '최종 행동: 기록 대기 · 시스템 예측과 사용자 YES/NO는 별도로 저장합니다.', anchor='w')
        self.action.pack(fill='x', padx=18, pady=(5, 2))
        self.policy_status = self._label(self.window, '개인화: 기본 정책 · 상단 버튼에서 수집/검증/적용/복원을 관리합니다.', anchor='w', wraplength=1100, justify='left')
        self.policy_status.pack(fill='x', padx=18)
        self.context_status = self._label(self.window, '몸·사물·움직임 관측 대기', anchor='w', justify='left', wraplength=1100)
        self.context_status.pack(fill='x', padx=18)
        toolbar = tk.Frame(self.window, bg='#f1f5f9')
        toolbar.pack(fill='x', padx=16, pady=4)
        self.filter = ttk.Combobox(toolbar, state='readonly', values=list(FILTER_LABELS), width=20)
        self.filter.set('전체 판단')
        self.filter.pack(side='left')
        self.filter.bind('<<ComboboxSelected>>', self._change_filter)
        ttk.Button(toolbar, text='최신 기록', command=self._newest).pack(side='left', padx=5)
        self.older = ttk.Button(toolbar, text='이전 기록', command=self._older, state='disabled')
        self.older.pack(side='left')
        ttk.Button(toolbar, text='선택 기록 평가', command=self.open_evaluation).pack(side='left', padx=4)
        self.summary = self._label(toolbar, '저장 기록을 읽고 있습니다.')
        self.summary.pack(side='left', padx=10)
        self.export_buttons = [ttk.Button(toolbar, text='전체 JSON 저장', command=lambda: self._export('all_json')),
                               ttk.Button(toolbar, text='YES/NO JSONL 저장', command=lambda: self._export('permission_jsonl'))]
        for button in self.export_buttons:
            button.pack(side='right', padx=3)

        panes = ttk.Panedwindow(self.window, orient='vertical')
        panes.pack(fill='both', expand=True, padx=16)
        table_frame = ttk.Frame(panes)
        columns = ('time', 'schema', 'vad', 'rms', 'prediction', 'action', 'response', 'delivery')
        self.tree = ttk.Treeview(table_frame, columns=columns, show='headings', height=6, selectmode='browse')
        titles = ('시각 (한국)', '버전', 'VAD', 'RMS', '규칙 예측', '최종 행동', '사용자 응답', '전달 상태')
        widths = (115, 45, 110, 95, 80, 135, 95, 110)
        for key, title, width in zip(columns, titles, widths):
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, minwidth=40, anchor='center')
        vertical = ttk.Scrollbar(table_frame, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=vertical.set)
        self.tree.pack(side='left', fill='both', expand=True)
        vertical.pack(side='right', fill='y')
        self.tree.bind('<<TreeviewSelect>>', self._select)
        panes.add(table_frame, weight=2)
        detail_frame = ttk.LabelFrame(panes, text='선택한 기록의 JSON · 예측과 사용자 응답은 다른 필드입니다')
        self.details = tk.Text(detail_frame, height=6, wrap='none', font=('Consolas', 10), state='disabled')
        detail_scroll = ttk.Scrollbar(detail_frame, orient='vertical', command=self.details.yview)
        self.details.configure(yscrollcommand=detail_scroll.set)
        self.details.pack(side='left', fill='both', expand=True)
        detail_scroll.pack(side='right', fill='y')
        panes.add(detail_frame, weight=1)

        footer = tk.Frame(self.window, bg='#f1f5f9')
        footer.pack(fill='x', padx=16, pady=6)
        footer.pack_configure(side='bottom', before=header)
        self._label(footer, f'자동 저장 SQLite: {self.history.path}', anchor='w').pack(fill='x')
        self.export_status = self._label(footer, f'JSON 내보내기 폴더: {ROOT / "runtime" / "exports"}  (버튼을 누르면 새 파일 생성)', anchor='w', wraplength=1060)
        self.export_status.pack(fill='x')

    def update(self, frame: Any, features: Any, prediction: Any, *, memory_error: str | None = None,
               probe_state: str | None = None, policy: dict[str, Any] | None = None) -> None:
        """노트북 호스트에서 현재 관측을 전달한다. 실제 판단/센서 Feature를 다시 만들지 않는다."""
        if self.closed:
            return
        if time.monotonic() - self._last_paint >= .5:
            if frame is not None:
                image = self.tk.PhotoImage(data=b'P6\n320 240\n255\n' + frame.tobytes(), format='PPM')
                self.image_label.configure(image=image, text='', width=320, height=240)
                self.image_label.image = image
            else:
                self.image_label.configure(image='', text='카메라 최신 프레임 없음\n연결 상태를 확인하세요.', width=39, height=12)
                self.image_label.image = None
            record = {'feature_schema_version': features.feature_schema_version, 'feature_vector': jsonable(features),
                      'interruptibility_prediction': prediction.value.value, 'prediction_reason': prediction.reason}
            self._show_policy(policy or {})
            self._show_observation(record, '현재 관측 · 약 0.5초마다 갱신')
            self.camera_status.configure(text=f'사용자 존재: {display_value(features.person_present)} · 질문 상태: {probe_state or "없음"}')
            if memory_error:
                self.camera_status.configure(text=f'기억 조회 오류: {memory_error} · 후보가 없으면 질문하지 않습니다.')
            self._last_paint = time.monotonic()
        self.window.update()

    def _show_observation(self, record: dict[str, Any], source: str) -> None:
        f = record.get('feature_vector') or {}
        legacy = record.get('feature_schema_version') not in ('2.0', '3.0', '4.0')
        self.context_status.configure(text=(
            f'존재 근거: {f.get("presence_source") or "UNKNOWN"} · 움직임: {display_value(f.get("motion_now"), 3)} '
            f'· 변화: {display_value(f.get("motion_change"), 3)} · 평균: {display_value(f.get("mean_motion_60s"), 3)}\n'
            f'사물: {f.get("objects") if f.get("objects") is not None else "UNKNOWN"} · '
            f'상체 관절: {display_value(f.get("upper_body_motion"), 3)} · 활동: {f.get("activity_state") or "UNKNOWN"} · 전환: {f.get("activity_transition") or "UNKNOWN"}\n'
            f'자세: {f.get("posture") or "UNKNOWN"} · 자세 전환: {f.get("posture_transition") or "UNKNOWN"} · 파형: {f.get("sound_kind") or "UNKNOWN"} · '
            f'환경음: {f.get("sound_event") or "UNKNOWN"} ({display_value(f.get("sound_event_score"), 2)})'))
        self.measurement_source.configure(text=source + (' · 1.0은 VAD/큰 소리 혼합값' if legacy else ''))
        percent = lambda value: 'UNKNOWN' if value is None else f'{value * 100:.1f}%'
        values = {'vad': '구버전 혼합값' if legacy else display_value(f.get('speech_active_now')),
                  'rms': display_value(f.get('sound_rms_now'), 4), 'dbfs': display_value(f.get('sound_dbfs_now'), 1),
                  'loud': display_value(f.get('loud_sound_now')), 'vad_ratio': '구버전 혼합값' if legacy else percent(f.get('speech_ratio_60s')),
                  'loud_ratio': percent(f.get('loud_sound_ratio_60s')),
                  'silence': '구버전 혼합값' if legacy else display_value(f.get('silence_duration_sec'), 1),
                  'quiet_sound': display_value(f.get('quiet_sound_duration_sec'), 1),
                  'mean_rms': display_value(f.get('mean_sound_rms_60s'), 4)}
        for key, value in values.items():
            self.fields[key].configure(text=value)
        value = record.get('interruptibility_prediction') or 'UNKNOWN'
        self.prediction.configure(text=f'규칙 예측: {value}', fg=COLORS.get(value, '#475569'))
        self.reason.configure(text=record.get('prediction_reason') or '관측이 아직 없습니다.')
        settings = record.get('settings') or {}
        if not self.live and settings.get('sound_block_rms') is not None:
            self.threshold = settings['sound_block_rms']
        graph_record = (record.get('decision_id'), f.get('timestamp'))
        # 저장 화면의 같은 마지막 행을 새 관측처럼 계속 그래프에 추가하지 않는다.
        if self.live or graph_record != self._last_graph_record:
            self._rms_history.append((time.monotonic(), f.get('sound_rms_now')))
            self._last_graph_record = graph_record
        self._draw_graph()

    def _show_policy(self, policy: dict[str, Any]) -> None:
        params = policy.get('parameters') or {}
        text = (f'정책 v{policy.get("revision", "미기록")} · '
                f'운영 규칙 기준 · '
                f'연속 조용함 {params.get("fallback_silence_seconds", "?")}초 · '
                f'말소리 비율 {params.get("quiet_speech_ratio", "?")} · 큰 소리 비율 {params.get("quiet_loud_sound_ratio", "?")} · '
                f'움직임 {params.get("motion_min_threshold", 0)}~{params.get("motion_block_threshold", "?")} / 변화 상한 {params.get("motion_change_threshold", "?")}')
        if policy.get('collection_strategy') == 'context_probe_v2':
            text += f'\n연구 수집 ON: 운영 예측이 NO여도 질문 가능 · 발화/큰 소리/관측 부족 차단 · 조용함 {policy["sampling_quiet_seconds"]}초'
        if policy.get('compatible') is False:
            text += ' · 장치/설정 변경으로 기본 임계값 사용 중'
        self.policy_status.configure(text=text)

    def _draw_graph(self) -> None:
        canvas = self.graph
        canvas.delete('all')
        width, height = max(canvas.winfo_width(), 200), 65
        now = time.monotonic()
        points = [(at, value) for at, value in self._rms_history if now - at <= 60]
        maximum = max([self.threshold * 2] + [value * 1.1 for _, value in points if value is not None])
        scale_y = lambda value: height - 10 - value / maximum * (height - 22)
        line = scale_y(self.threshold)
        canvas.create_line(0, line, width, line, fill='#dc2626', dash=(4, 3))
        canvas.create_text(5, 5, text=f'최근 RMS · 차단선 {self.threshold:g} · 디지털 진폭', anchor='nw', fill='#475569', font=('맑은 고딕', 9))
        previous = None
        for at, value in points:
            current = None if value is None else (width - (now - at) / 60 * width, scale_y(value))
            if previous is not None and current is not None:
                canvas.create_line(*previous, *current, fill='#2563eb', width=2)
            previous = current

    def _change_filter(self, event: Any = None) -> None:
        self.filter_name = FILTER_LABELS[self.filter.get()]
        self._newest()

    def _newest(self) -> None:
        self.before_rowid, self.selected_id = None, None
        self._show_detail({'message': '기록을 선택하면 JSON을 표시합니다.'})
        self.worker.query(filter_name=self.filter_name, before_rowid=None, selected_id=None)

    def _older(self) -> None:
        if self.next_before_rowid:
            self.before_rowid, self.selected_id = self.next_before_rowid, None
            self._show_detail({'message': '이전 페이지를 읽고 있습니다.'})
            self.worker.query(before_rowid=self.before_rowid, selected_id=None)

    def _select(self, event: Any = None) -> None:
        selected = self.tree.selection()
        if selected and selected[0] != self.selected_id:
            self.selected_id = selected[0]
            self.worker.query(selected_id=self.selected_id)
            if self.selected_id in self._rows:
                self._show_detail(self._rows[self.selected_id])

    def _show_detail(self, record: dict[str, Any]) -> None:
        text = json.dumps({key: value for key, value in record.items() if key != '_rowid'}, ensure_ascii=False, indent=2)
        if text == self._detail_text:
            return
        self._detail_text = text
        self.details.configure(state='normal')
        self.details.delete('1.0', 'end')
        self.details.insert('1.0', text)
        self.details.configure(state='disabled')

    def _export(self, kind: str) -> None:
        try:
            self.worker.exports.put_nowait(kind)
        except Full:
            return
        for button in self.export_buttons:
            button.configure(state='disabled')
        self.export_status.configure(text='JSON 파일을 저장하고 있습니다. 센서 판단은 계속 실행됩니다.')

    def _poll(self) -> None:
        if self.closed:
            return
        if self._answer_future and self._answer_future.done():
            future, self._answer_future = self._answer_future, None
            try:
                answer = future.result()
                self.answer_result.configure(text=f'버튼 응답 {answer["label"]} 저장 완료' if answer['accepted'] else
                                              '저장하지 않았습니다: 질문이 만료됐거나 이미 응답했습니다.')
            except Exception as error:
                self._submitted_probe_id = None
                self.answer_result.configure(text=f'응답 저장 실패: {type(error).__name__}')
            self.worker.query()
        enabled = bool(self.on_permission and self._answer_probe_id and self._answer_future is None
                       and self._answer_probe_id != self._submitted_probe_id
                       and self._answer_deadline and datetime.now(timezone.utc) < self._answer_deadline)
        for button in (self.answer_yes, self.answer_no):
            button.configure(state='normal' if enabled else 'disabled')
        try:
            result = self.worker.results.get_nowait()
        except Empty:
            result = None
        if result:
            exported = result.get('export')
            if exported:
                for button in self.export_buttons:
                    button.configure(state='normal')
                self.last_export = exported.get('path')
                self.export_status.configure(text=f'JSON 저장 실패: {exported["error"]}' if exported.get('error') else
                    f'JSON 저장 완료 ({exported["rows"]}행): {exported["path"]}')
            if result.get('error'):
                self.summary.configure(text=result['error'])
            else:
                self._apply_history(result)
        self._poll_after_id = self.window.after(100, self._poll)

    def _apply_history(self, result: dict[str, Any]) -> None:
        self._latest = result['latest']
        question = result.get('latest_question')
        self._answer_probe_id = None
        self._answer_deadline = None
        if question and question.get('permission_state') == 'AWAITING_RESPONSE':
            # 전사 유예는 새 버튼 답변의 추가 시간이 아니다. 원래 답변 기한까지만 활성화한다.
            deadline = question.get('permission_response_deadline') or question.get('live_deadline')
            if deadline:
                self._answer_probe_id = question['probe_id']
                self._answer_deadline = datetime.fromisoformat(deadline)
        if question:
            text = '최근 질문: ' + permission_display(question)
            deadline = question.get('live_deadline')
            if deadline and question.get('permission_state') == 'AWAITING_RESPONSE':
                seconds = max(0, (datetime.fromisoformat(deadline)-datetime.now(timezone.utc)).total_seconds())
                text += f' · 남은 {seconds:.0f}초'
            recognized = question.get('permission_response_text')
            if recognized:
                text += ('\n버튼 응답: ' if question.get('permission_response_method') == 'BUTTON' else '\n인식한 답변: ') + recognized[:60]
            elif question.get('permission_state') == 'AWAITING_RESPONSE':
                text += '\n질문이 끝난 뒤 “네” / “아니요”로 답하세요.'
            self.response_status.configure(text=text)
        if not self.live and self._latest:
            self._show_observation(self._latest, '저장된 마지막 판단 · ' + local_time(self._latest.get('timestamp')) + ' KST')
            self._show_policy(self._latest.get('policy') or {})
        if self._latest:
            self.action.configure(text=f'저장된 최종 행동: {self._latest.get("final_decision")} · {self._latest.get("decision_reason") or self._latest.get("prediction_reason") or ""}')
        query = result['query']
        if query['filter_name'] != self.filter_name or query['before_rowid'] != self.before_rowid:
            return
        self.summary.configure(text=f'최신 번호 {result["latest_sequence"]:,} · 현재 {len(result["records"])}개 · YES {result["yes"]}/NO {result["no"]}')
        self.next_before_rowid = result['next_before_rowid']
        self.older.configure(state='normal' if self.next_before_rowid else 'disabled')
        self._rows = {record['decision_id']: record for record in result['records']}
        for item in self.tree.get_children():
            if item not in self._rows:
                self.tree.delete(item)
        for position, (identity, record) in enumerate(self._rows.items()):
            if self.tree.exists(identity):
                self.tree.item(identity, values=history_values(record))
                self.tree.move(identity, '', position)
            else:
                self.tree.insert('', position, iid=identity, values=history_values(record))
        if self.selected_id is None and self._rows:
            self.selected_id = next(iter(self._rows))
            self.worker.query(selected_id=self.selected_id)
        if self.selected_id in self._rows:
            self.tree.selection_set(self.selected_id)
            self._show_detail(self._rows[self.selected_id])
        elif query.get('selected_id') == self.selected_id and result.get('selected'):
            self._show_detail(result['selected'])

    def open_evaluation(self) -> None:
        """선택한 출력 ID를 고정해 질문/알림 평가를 따로 받는다. DB 쓰기는 작업 thread에서 수행한다."""
        record = self._rows.get(self.selected_id, {})
        if record.get('delivery_status') != 'DELIVERED' or record.get('output_kind') not in ('PERMISSION', 'NOTIFICATION'):
            self.export_status.configure(text='실제 전달된 허용 질문 또는 알림 기록을 먼저 선택하세요.')
            return
        identity = record['decision_id']
        permission = record['output_kind'] == 'PERMISSION'
        dialog = self.tk.Toplevel(self.window)
        dialog.title('질문 타이밍 평가' if permission else '알림 타이밍 · 도움 평가')
        self.ttk.Label(dialog, text=f'평가 대상 ID: {identity}\n허락 YES/NO와 별도입니다. 평가하지 않은 항목은 그대로 둡니다.', padding=12).pack()
        choices = [('question_timing_label', '이 질문을 받은 시점이 괜찮았나요?')] if permission else [
            ('notification_timing_label', '이 알림을 받은 시점이 괜찮았나요?'), ('helpfulness_label', '알림 내용이 도움이 되었나요?')]
        values = {}
        for field, title in choices:
            line = self.ttk.Frame(dialog, padding=8)
            line.pack(fill='x')
            self.ttk.Label(line, text=title + ' (저장값: ' + str(record.get(field) or '미평가') + ')').pack(side='left')
            choice = self.ttk.Combobox(line, values=('평가 안 함', 'YES', 'NO'), state='readonly', width=12)
            choice.set('평가 안 함')
            choice.pack(side='right')
            values[field] = choice
        status = self.ttk.Label(dialog, text='', padding=8)
        status.pack()
        def save() -> None:
            labels = {field: choice.get() for field, choice in values.items() if choice.get() in ('YES', 'NO')}
            if not labels:
                status.configure(text='평가할 항목을 선택하세요.')
                return
            button.configure(state='disabled')
            for choice in values.values():
                choice.configure(state='disabled')
            rated_at = datetime.now(timezone.utc)
            def persist() -> None:
                from .storage import SQLiteStore, DecisionLogger
                store = SQLiteStore(self.history.path)
                try:
                    DecisionLogger(store).record_feedback(identity, '화면에서 사용자가 직접 평가', rated_at=rated_at, **labels)
                finally:
                    store.close()
            future = self._answer_executor.submit(persist)
            def done() -> None:
                if not dialog.winfo_exists():
                    return
                if not future.done():
                    dialog.after(100, done)
                    return
                try:
                    future.result()
                    status.configure(text='평가 저장 완료 · 전체 JSON 저장에도 포함됩니다.')
                    for choice in values.values():
                        choice.set('평가 안 함')
                    self.worker.query()
                except Exception as error:
                    status.configure(text=f'저장 실패: {error}')
                button.configure(state='normal')
                for choice in values.values():
                    choice.configure(state='readonly')
            dialog.after(100, done)
        button = self.ttk.Button(dialog, text='평가 저장', command=save)
        button.pack(pady=8)
        for field, title in choices:
            target = field.removesuffix('_label')
            self.ttk.Button(dialog, text=target + ' JSONL 저장', command=lambda t=target: self._export(t + '_jsonl')).pack(pady=3)

    def open_tuning(self) -> None:
        """기록 조회는 읽기 전용이며 개인화 변경은 별도 창의 명시적 버튼에서만 수행한다."""
        if self.tuning_panel and not self.tuning_panel.closed:
            self.tuning_panel.window.lift()
            return
        from .tuning_panel import TuningPanel
        self.tuning_panel = TuningPanel(self.window, self.history.path)

    def _answer(self, label: str) -> None:
        """클릭 때 질문 ID/시각을 고정한다. SQLite 저장은 작업 스레드에서 수행한다."""
        at = datetime.now(timezone.utc)
        if (self._answer_future is not None or not self.on_permission or not self._answer_probe_id
                or not self._answer_deadline or at >= self._answer_deadline):
            return
        identity = self._answer_probe_id
        self._submitted_probe_id = identity
        self._answer_probe_id = None
        for button in (self.answer_yes, self.answer_no):
            button.configure(state='disabled')
        self.answer_result.configure(text='버튼 응답을 저장하고 있습니다.')
        self._answer_future = self._answer_executor.submit(self.on_permission, identity, label, at)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            if self.tuning_panel and not self.tuning_panel.closed:
                self.tuning_panel.close()
            if self.on_close:
                self.on_close()
            self.window.after_cancel(self._poll_after_id)
            self.worker.close()
            self._answer_executor.shutdown(wait=True, cancel_futures=True)
            self.window.destroy()


def run_dashboard(db_path: str | Path, *, duration: float | None = None) -> None:
    """센서를 열지 않는 저장 기록 화면. 기록 조회와 사용자가 선택한 출력의 별도 평가를 지원한다."""
    dashboard = ProactiveDashboard(db_path)
    if duration:
        dashboard.window.after(round(duration * 1000), dashboard.close)
    try:
        dashboard.window.mainloop()
    finally:
        dashboard.close()
