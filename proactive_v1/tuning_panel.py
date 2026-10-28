"""개인화 화면. Tk는 표시만 하고 최적화/SQLite 작업은 한 작업 스레드에서 수행한다."""

from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from pathlib import Path
import json
from typing import Any

from .calibration import GRID, dataset_hash, prepare_samples
from .dashboard_data import ROOT
from .personalization import PolicyRepository
from .storage import SQLiteStore


def run_policy_job(path: Path, action: str, arguments: tuple = ()) -> dict[str, Any]:
    """화면과 실장치 실행은 같은 DB를 공유한다. Agent 재시작/장치 호출은 하지 않는다."""
    path = path.resolve()
    if not path.is_relative_to(ROOT) or not path.is_file():
        raise ValueError('proactive_v1 내부의 기존 파이프라인 DB를 선택하세요.')
    store = SQLiteStore(path)
    try:
        repo = PolicyRepository(store)
        message = ''
        if action == 'validate':
            repo.validate(*arguments)
        elif action == 'apply':
            repo.apply(*arguments)
            message = '검증된 임계값을 저장했습니다. 실행 중 Agent의 다음 판단부터 반영됩니다.'
        elif action == 'restore':
            repo.restore(*arguments)
            message = '선택한 임계값으로 복원했습니다. 수집 모드는 꺼졌습니다.'
        elif action == 'collection':
            repo.set_collection(*arguments)
            message = '수집 설정을 저장했습니다. 대기 후보와 기존 질문 간격을 함께 확인합니다.'
        elif action == 'trial':
            repo.add_trial_candidate()
            message = '수집용 시험 후보 하나를 추가했습니다. 실제 장치 Agent를 실행해야 질문합니다.'
        elif action != 'refresh':
            raise ValueError('알 수 없는 개인화 작업입니다.')
        state, report = repo.current(), repo.latest_report()
        context_error, samples, excluded, settings = None, [], {}, None
        try:
            settings, profile = repo.context()
            samples, excluded = prepare_samples(repo.records(), settings, profile)
        except ValueError as exc:
            context_error = str(exc)
        with store.lock:
            latest = store.connection.execute('SELECT payload FROM decisions ORDER BY rowid DESC LIMIT 1').fetchone()
        last = json.loads(latest['payload']) if latest else {}
        return {'state': state, 'versions': repo.versions(), 'report': report,
                'sample_count': len(samples), 'yes': sum(s['label'] == 'YES' for s in samples),
                'response_methods': dict(Counter(s['response_method'] for s in samples)),
                'motion_distribution': {band: dict(Counter(s['label'] for s in samples if s['motion_band'] == band))
                                        for band in ('low', 'medium', 'high', 'unknown')},
                'no': sum(s['label'] == 'NO' for s in samples), 'excluded': excluded,
                'settings': settings, 'dataset_hash': dataset_hash(samples),
                'observed_revision': (last.get('policy') or {}).get('revision'),
                'context_error': context_error, 'message': message}
    finally:
        store.close()


class TuningPanel:
    """수집 → 검증 → 적용 → 복원 순서가 한 창에서 보이도록 구성한다."""

    def __init__(self, parent: Any, path: Path) -> None:
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk, self.path = tk, ttk, path
        self.closed, self.data, self.future = False, None, None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='PolicyWorker')
        self.window = tk.Toplevel(parent)
        self.window.title('MindMate — YES/NO 기반 개인화')
        self.window.geometry('1020x760')
        self.window.minsize(850, 630)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.buttons = []
        self._build()
        self.submit('refresh')
        self.window.after(100, self._poll)

    def button(self, parent: Any, text: str, command: Any) -> Any:
        button = self.ttk.Button(parent, text=text, command=command)
        button.pack(side='left', padx=4, pady=4)
        self.buttons.append(button)
        return button

    def _build(self) -> None:
        tk, ttk = self.tk, self.ttk
        outer = ttk.Frame(self.window, padding=12)
        outer.pack(fill='both', expand=True)
        # 아래 상태줄의 공간을 먼저 확보해 작은 노트북 화면에서도 결과를 볼 수 있게 한다.
        self.status = ttk.Label(outer, text=f'정책·보고서 저장: {self.path}', wraplength=970)
        self.status.pack(side='bottom', anchor='w')
        ttk.Label(outer, text='내 YES/NO로 질문 시점 조정', font=('맑은 고딕', 16, 'bold')).pack(anchor='w')
        ttk.Label(outer, text='모델: 규칙 + Grid Search · 질문 직전 특징만 사용 · 검증 통과 후 직접 적용').pack(anchor='w')
        self.current = ttk.Label(outer, text='현재 정책을 읽는 중입니다.', wraplength=970)
        self.current.pack(anchor='w', pady=6)

        collection = ttk.LabelFrame(outer, text='1. 데이터 수집', padding=8)
        collection.pack(fill='x')
        line = ttk.Frame(collection)
        line.pack(fill='x')
        self.collection = tk.BooleanVar(value=False)
        self.collection_check = ttk.Checkbutton(line, text='수집 모드 켜기', variable=self.collection)
        self.collection_check.pack(side='left')
        ttk.Label(line, text='질문 최소 간격(초)').pack(side='left', padx=8)
        self.interval = ttk.Spinbox(line, from_=30, to=3600, increment=30, width=7)
        self.interval.set('60')
        self.interval.pack(side='left')
        self.button(line, '수집 설정 저장', self._collection)
        self.button(line, '수집용 시험 후보 1개 추가', lambda: self.submit('trial'))
        self.continuous = tk.BooleanVar(value=False)
        ttk.Checkbutton(collection, text='연속 연구 수집: 알림 전달 후 새 시험 후보 자동 추가 (실제 기억 아님)', variable=self.continuous).pack(anchor='w')
        ttk.Label(collection, text='연구 수집은 움직임/작업 때문에 운영 규칙이 NO여도 질문할 수 있습니다. 현재 발화/큰 소리/관측 부족은 차단합니다.\n'
                  '연속 연구 수집을 켜면 후보가 없을 때 시험 후보를 추가합니다. 간격은 30~3600초이며 60초부터 시험하세요.',
                  wraplength=940).pack(anchor='w')
        self.samples = ttk.Label(collection, text='사용자 레이블 확인 중')
        self.samples.pack(anchor='w', pady=(5, 0))
        self.diversity = ttk.Label(collection, text='움직임 구간별 YES/NO와 응답 방식을 확인합니다.', wraplength=940)
        self.diversity.pack(anchor='w')

        tuning = ttk.LabelFrame(outer, text='2. 임계값 비교와 검증', padding=8)
        tuning.pack(fill='x', pady=8)
        line = ttk.Frame(tuning)
        line.pack(fill='x')
        self.parameters = {}
        for key, title in (('fallback_silence_seconds', '연속 조용한 시간(초)'),
                           ('quiet_speech_ratio', '최근 말소리 비율'), ('quiet_loud_sound_ratio', '최근 큰 소리 비율'),
                           ('motion_min_threshold', '움직임 하한'), ('motion_block_threshold', '움직임 상한'), ('motion_change_threshold', '움직임 변화 상한')):
            if key == 'motion_min_threshold':
                line = ttk.Frame(tuning)
                line.pack(fill='x')
            ttk.Label(line, text=title).pack(side='left', padx=(4, 3))
            box = ttk.Combobox(line, values=GRID[key], width=5, state='readonly')
            box.set(str(GRID[key][0]))
            box.pack(side='left', padx=(0, 8))
            self.parameters[key] = box
        line = ttk.Frame(tuning)
        line.pack(fill='x')
        self.button(line, '최적값 찾기 · 검증', lambda: self.submit('validate'))
        self.button(line, '선택 값 검증', self._validate_manual)
        self.apply_button = self.button(line, '검증 결과 적용', self._apply)
        self.button(line, '새로고침', lambda: self.submit('refresh'))
        ttk.Label(tuning, text='앞 70%에서 선택 → 뒤 30%에서 검증. 최소 40개·3일, 두 구간에 YES/NO 각각 5개 필요.\n'
                  '움직임/변화 상한도 비교합니다. 사물·자세·소리 유형은 연구용 기록이며 현재 규칙의 학습 변수는 아닙니다.', wraplength=940).pack(anchor='w')
        self.gate = ttk.Label(tuning, text='검증을 실행하면 적용 가능 여부와 이유가 나옵니다.', wraplength=940)
        self.gate.pack(anchor='w', pady=4)
        self.metrics = ttk.Treeview(tuning, columns=('n', 'loss', 'fp', 'fn', 'ask', 'precision'), show='tree headings', height=2)
        self.metrics.heading('#0', text='시간순 검증 구간')
        self.metrics.column('#0', width=150)
        for key, title in [('n', '표본 수'), ('loss', '손실 ↓'), ('fp', 'NO인데 질문'),
                           ('fn', 'YES인데 대기'), ('ask', '질문 예측 수'), ('precision', '질문 예측 중 YES')]:
            self.metrics.heading(key, text=title)
            self.metrics.column(key, width=120, anchor='center')
        self.metrics.pack(fill='x')

        versions = ttk.LabelFrame(outer, text='3. 이전 설정으로 되돌리기', padding=8)
        versions.pack(fill='x')
        self.version = ttk.Combobox(versions, state='readonly', width=65)
        self.version.pack(side='left', fill='x', expand=True)
        self.button(versions, '선택한 버전 복원', self._restore)
        self.detail = tk.Text(outer, height=6, wrap='word', font=('맑은 고딕', 10), state='disabled')
        self.detail.pack(fill='both', expand=True, pady=8)

    def submit(self, action: str, *arguments: Any) -> None:
        if self.closed or self.future:
            return
        self.future = self.executor.submit(run_policy_job, self.path, action, arguments)
        for button in self.buttons:
            button.configure(state='disabled')
        self.status.configure(text='처리 중입니다. 센서 판단과 데이터 저장은 계속됩니다.')

    def _collection(self) -> None:
        if self.data:
            try:
                interval = int(self.interval.get())
            except ValueError:
                self.status.configure(text='질문 간격은 30~3600초 정수로 입력하세요.')
                return
            self.submit('collection', self.collection.get(), interval, self.data['state']['revision'], self.continuous.get())

    def _validate_manual(self) -> None:
        self.submit('validate', {key: float(box.get()) for key, box in self.parameters.items()})

    def _apply(self) -> None:
        if self.data and self.data['report']:
            self.submit('apply', self.data['report']['report_id'], self.data['state']['revision'])

    def _restore(self) -> None:
        if self.data and self.version.get():
            self.submit('restore', int(self.version.get().split(' · ')[0]), self.data['state']['revision'])

    def _poll(self) -> None:
        if self.closed:
            return
        if self.future and self.future.done():
            future, self.future = self.future, None
            for button in self.buttons:
                button.configure(state='normal')
            self.apply_button.configure(state='disabled')
            try:
                self.show(future.result())
            except Exception as exc:
                self.status.configure(text=f'처리하지 못했습니다: {exc}')
        self.window.after(100, self._poll)

    def show(self, data: dict[str, Any]) -> None:
        """결과를 GUI thread에서만 표시한다. 원본 기록이나 정책을 변경하지 않는다."""
        self.data = data
        state, report = data['state'], data['report']
        effective = data['settings'] or state['overrides']
        def threshold_text(values):
            if not values:
                return '기본 설정'
            return (f'조용함 {values.get("fallback_silence_seconds", "?")}초 · '
                    f'말소리 {values.get("quiet_speech_ratio", 0):.0%} · 큰 소리 {values.get("quiet_loud_sound_ratio", 0):.0%}')
        self.current.configure(text=f'저장 정책 v{state["revision"]} · 최근 Agent 반영 버전: {data["observed_revision"] or "없음/구버전"}\n'
            f'운영 기준: {threshold_text(effective)} · 반영 버전이 다르면 새로고침하세요. 구버전 Agent는 재실행이 필요합니다.')
        self.collection.set(state['collection'])
        self.continuous.set(state.get('continuous', False))
        self.interval.set(str(state['collection_interval_seconds']))
        self.samples.configure(text=f'유효 질문 {data["sample_count"]}개 · 사용자 YES {data["yes"]} / NO {data["no"]} · '
                               f'제외 {sum(data["excluded"].values())}개')
        distribution = data.get('motion_distribution') or {}
        groups = [f'{name}: YES {distribution.get(key, {}).get("YES", 0)} / NO {distribution.get(key, {}).get("NO", 0)}'
                  for key, name in (('low', '작음 <0.05'), ('medium', '중간 <0.3'), ('high', '큼 ≥0.3'))]
        methods = data.get('response_methods') or {}
        self.diversity.configure(text=' · '.join(groups)+f'\n응답 방식: 버튼 {methods.get("BUTTON", 0)} · 음성 {methods.get("VOICE", 0)} · 이전/기타 {sum(v for k,v in methods.items() if k not in ("BUTTON", "VOICE"))}')
        for key, box in self.parameters.items():
            value = (report or {}).get('parameters') or effective
            if value.get(key) is not None:
                box.set(str(value[key]))
        actions = {'INITIAL': '기본', 'APPLY': '검증 적용', 'RESTORE': '복원',
                   'COLLECTION_ON': '수집 켬', 'COLLECTION_OFF': '수집 끔'}
        self.version['values'] = [f'{v["revision"]} · {actions.get(v["action"], v["action"])} · '
                                 f'{threshold_text(v["overrides"])} · {v["changed_at"]}' for v in data['versions']]
        if data['versions']:
            self.version.current(0)
        for item in self.metrics.get_children():
            self.metrics.delete(item)
        current_report = bool(report and report.get('base_revision') == state['revision'] and
                              report.get('dataset_hash') == data['dataset_hash'])
        eligible = bool(current_report and report['eligible'])
        self.apply_button.configure(state='normal' if eligible else 'disabled')
        reason = ('적용 가능: 검증 표본에서 개선되었습니다. 실제 사용 결과는 계속 관찰하세요.' if eligible else
                  '이전 검증 결과입니다. 현재 정책/데이터로 다시 검증하세요.' if report and not current_report else
                  ' / '.join(report['reasons']) if report else '최적값 찾기 또는 선택 값 검증을 실행하세요.')
        self.gate.configure(text=reason)
        if report and report.get('validation'):
            for key, label in [('baseline', '기존 기준'), ('candidate', '후보 기준')]:
                row = report['validation'][key]
                self.metrics.insert('', 'end', text=label, values=(row['n'], f'{row["loss"]:.3f}', row['fp'], row['fn'],
                    row['predicted_yes'], '없음' if row['precision'] is None else f'{row["precision"]:.1%}'))
        detail = {'제외한 기록': data['excluded'], '검증_보고서': report,
                  '해석': '질문한 표본의 오프라인 비교입니다. 전체 상황의 성능을 보장하지 않습니다. '
                          '같은 검증자료를 보고 반복 조정하면 과적합될 수 있어 새 날짜의 응답으로 다시 확인하세요.'}
        self.detail.configure(state='normal')
        self.detail.delete('1.0', 'end')
        self.detail.insert('1.0', json.dumps(detail, ensure_ascii=False, indent=2))
        self.detail.configure(state='disabled')
        self.status.configure(text=data['context_error'] or data['message'] or f'정책·검증 보고서 저장: {self.path}')

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.executor.shutdown(wait=False, cancel_futures=True)
            self.window.destroy()
