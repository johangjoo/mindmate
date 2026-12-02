"""One optional daemon reader for the entire process, never one per session."""
from __future__ import annotations

import queue
import sys
import threading


class ConsoleInput:
    def __init__(self) -> None:
        self._commands: queue.Queue[str] = queue.Queue()
        self._started = False

    def poll(self) -> str | None:
        if not self._started:
            self._started = True
            if sys.stdin is not None and sys.stdin.isatty():
                threading.Thread(target=self._read, daemon=True).start()
        try:
            return self._commands.get_nowait()
        except queue.Empty:
            return None

    def _read(self) -> None:
        while True:
            try:
                line = input("\ncommand> ")
            except (EOFError, OSError):
                return  # Service/closed stdin doesn't end the voice session.
            self._commands.put(line.strip())


poll_console_command = ConsoleInput().poll
