"""Notebook adapter: one camera shared by local preview and voice STOP."""
import queue
import os
import time

from gesture_input import GestureInput


class DeskCamera(GestureInput):
    def __init__(self, **kwargs):
        super().__init__(controllable=True, hand_enabled=False, **kwargs)
        if os.name == 'nt':
            self.command.extend(['--opencv-backend', 'dshow'])

    def clear(self):
        self.clear_stops()

    def restart_hand_tracking(self):
        self.set_hand_enabled(self.hand_enabled, reset=True)

    def frames_after(self, since):
        with self.frame_lock:
            return [dict(f) for f in self.frames if f['captured_at'] > since]

    def press(self):
        with self._event_lock:
            if not self.hand_enabled:
                return
            self.clear()
            try:
                self.events.put_nowait(time.monotonic())
            except queue.Full:
                pass
