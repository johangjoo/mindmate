"""Bounded server-side notice scheduler; never invokes an LLM or robot."""
import logging
import threading

log = logging.getLogger(__name__)


class TaskNoticeWorker:
    def __init__(self, get_conn, *, interval=20):
        self.get_conn = get_conn
        self.interval = interval
        self.stop_event = threading.Event()
        self.thread = None
        self.last_success = None
        self.error = None
        self.cursor = None
        self.push_cursor = None
        self.account_failures = 0

    def start(self):
        if self.thread is not None and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self.run, name='mindmate-task-notices',daemon=True)
        self.thread.start()

    def run(self):
        from datetime import datetime, timezone
        from server.task_notices import reconcile
        from server.web_push import run_push_once
        while not self.stop_event.is_set():
            try:
                result = reconcile(self.get_conn,after_user=self.cursor,stop_event=self.stop_event)
                self.cursor = result.get('next_cursor')
                self.account_failures = result.get('failed',0)
                if not self.stop_event.is_set():
                    pushed = run_push_once(self.get_conn,stop_event=self.stop_event,max_attempts=2,
                                           after_cursor=self.push_cursor)
                    self.push_cursor = pushed.get('next_cursor')
                self.last_success = datetime.now(timezone.utc).isoformat()
                self.error = 'SomeAccountsDeferred' if self.account_failures else None
            except Exception as exc:
                # Endpoint, key, task text and database connection details stay private.
                self.error = type(exc).__name__
                log.warning('Task notice cycle failed: %s', self.error)
            self.stop_event.wait(self.interval)

    def stop(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=30)
            if self.thread.is_alive():
                log.warning('Task notice worker is draining')

    def status(self):
        return dict(running=bool(self.thread and self.thread.is_alive()),
                    last_success=self.last_success, error=self.error, account_failures=self.account_failures)
