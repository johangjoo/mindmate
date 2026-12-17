"""Local single-person check for Pi automatic reminders, independent of STOP."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path


# YSI 6454347, v3.5/proactive_v1/model_manifest.json and perception.py.
MODEL_SHA = {
    'mobilenet.prototxt': '2d180f723b3109e21f8287f6b3c691390d07b60eed998327cd3259ffa0e50608',
    'mobilenet.caffemodel': '52eed8be80522c152a17fb56740de705b79881bde1a167e0e747310523685fc7',
}


class PersonCounter:
    def __init__(self, root=Path(os.environ.get('MINDMATE_HOST_ROOT') or Path(__file__).resolve().parents[1]) / 'gesture/models'):
        import cv2
        for name, expected in MODEL_SHA.items():
            with (root / name).open('rb') as stream:
                digest = hashlib.sha256()
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
            if digest.hexdigest() != expected:
                raise ValueError('unexpected person detector weights')
        self.net = cv2.dnn.readNetFromCaffe(str(root / 'mobilenet.prototxt'),
                                             str(root / 'mobilenet.caffemodel'))
        self.faces = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) /
                                                 'haarcascade_frontalface_default.xml'))
        if self.faces.empty() or self.net.empty():
            raise RuntimeError('person detector unavailable')

    def count(self, bgr):
        import cv2
        reduced = cv2.resize(bgr, (320, 240))
        gray = cv2.cvtColor(reduced, cv2.COLOR_BGR2GRAY)
        faces = self.faces.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30))
        self.net.setInput(cv2.dnn.blobFromImage(reduced, 1 / 127.5, (300, 300), 127.5))
        # MobileNet SSD VOC class 15 = person. Do not count face and body twice.
        bodies = sum(1 for item in self.net.forward().reshape(-1, 7)
                     if int(item[1]) == 15 and float(item[2]) >= .6)
        return max(len(faces), bodies)


class ScenePresence:
    """Never queue camera frames behind a slow inference or block hand detection."""
    def __init__(self, factory=PersonCounter):
        self._factory = factory
        self._counter = None
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='PiPresence')
        self._pending = None
        self._started = float('-inf')
        self._last = None
        self._digest = self._same_since = None
        self._invalidated_at = float('-inf')

    def _count(self, frame):
        if self._counter is None:
            self._counter = self._factory()
        return self._counter.count(frame)

    def observe(self, bgr, gray, at):
        digest = hashlib.sha256(bgr.tobytes()).digest()
        if digest != self._digest:
            self._digest, self._same_since = digest, at
        deviation = float(gray.std())
        if deviation < 1 or (deviation < 5 and float(gray.mean()) < 3) or at - self._same_since >= 3:
            self._last = None
            self._invalidated_at = at
            return dict(people=None, ok=False, at=at)
        if self._pending is not None and self._pending.done():
            try:
                count = self._pending.result()
                if self._started > self._invalidated_at:
                    self._last = dict(people=count, ok=True, at=self._started)
            except Exception:
                # Keep the camera/STOP service alive. No valid count means no speech.
                self._last = None
            self._pending = None
        if self._pending is None and at - self._started >= .6:
            self._started = at
            self._pending = self._pool.submit(self._count, bgr.copy())
        return self._last or dict(people=None, ok=False, at=at)

    def close(self):
        self._pool.shutdown(wait=True, cancel_futures=True)
