"""각 입력은 최신 값 하나만 유지한다. 카메라는 수집 스레드 한 곳에서만 연다."""

import queue
import threading
import time
import traceback
from datetime import datetime

from ..hardware import OpenCVCamera, SoundDeviceMicrophone
from ..models import AudioObservation, Observation, VisualObservation
from ..perception import AudioPerceptor
from ..pipeline import ProactivePipeline
from .vision import FaceEstimator


class LatestValue:
    def __init__(self):
        self.lock = threading.Lock()
        self.value = None

    def set(self, value):
        with self.lock:
            self.value = value

    def get(self):
        with self.lock:
            return self.value

    def set_if_empty(self, value):
        with self.lock:
            if self.value is None:
                self.value = value


class InputWorkers:
    def __init__(self, root, settings, avatar, calibration):
        self.root, self.settings, self.avatar, self.calibration = root, settings, avatar, calibration
        self.stop = threading.Event()
        self.frame, self.audio, self.result = LatestValue(), LatestValue(), LatestValue()
        self.error = LatestValue()
        self.threads = []
        self.started = time.monotonic()

    def start(self):
        for name, target in (("camera", self.capture), ("audio", self.hear), ("face", self.infer)):
            thread = threading.Thread(target=self.guard, args=(name,target), name=f"avatar-{name}")
            self.threads.append(thread)
            thread.start()

    def guard(self, name, target):
        try:
            target()
        except Exception as error:
            # 종료 중 다른 장치에서 난 오류가 최초 원인을 덮어쓰지 않도록 한다.
            self.error.set_if_empty({
                "worker": name,
                "message": f"{name}: {type(error).__name__}: {error}",
                "traceback": traceback.format_exc(),
            })
            self.stop.set()

    def capture(self):
        import cv2
        camera = OpenCVCamera(self.settings.raw["camera_index"])
        try:
            if not camera.is_open():
                raise RuntimeError("카메라를 열 수 없습니다. run.py --devices로 확인하세요.")
            camera._capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.avatar["capture"]["width"])
            camera._capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.avatar["capture"]["height"])
            camera._capture.set(cv2.CAP_PROP_FPS, self.avatar["capture"]["fps"])
            while not self.stop.is_set():
                ok, frame = camera.read()
                if not ok:
                    raise RuntimeError("카메라 프레임 수집이 중단되었습니다.")
                self.frame.set((time.monotonic(), frame))
        finally:
            camera.close()

    def hear(self):
        samples = queue.Queue(maxsize=1)
        def receive(data):
            try:
                samples.get_nowait()
            except queue.Empty:
                pass
            try:
                samples.put_nowait((time.monotonic(), data))
            except queue.Full:
                pass
        perceptor = AudioPerceptor(self.settings.raw)
        raw = self.settings.raw
        microphone = SoundDeviceMicrophone(raw["microphone_index"], raw["audio_sample_rate"], raw["audio_block_seconds"], receive)
        try:
            while not self.stop.is_set():
                try:
                    timestamp, data = samples.get(timeout=.1)
                except queue.Empty:
                    continue
                self.audio.set((timestamp, perceptor.observe(data, microphone.sample_rate)))
        finally:
            microphone.close()

    def infer(self):
        estimator = FaceEstimator(self.root/self.avatar["face_model"], self.avatar, self.calibration)
        pipeline = ProactivePipeline(self.settings, write_log=False)
        previous = None
        try:
            while not self.stop.is_set():
                started = time.monotonic()
                packet = self.frame.get()
                if packet is None or packet[0] == previous:
                    self.stop.wait(.01)
                    continue
                previous, frame = packet
                if started-previous > self.avatar["max_frame_age"]:
                    continue
                sample = estimator.observe(frame, previous)
                audio = self.audio.get()
                observed_audio = audio[1] if audio else AudioObservation()
                observation = Observation(datetime.now(), VisualObservation(person_count=sample.features.get("faces",0)), observed_audio)
                _, triggers, _, _ = pipeline.process(observation)
                self.result.set((sample, any(t.kind=="do_not_disturb" for t in triggers),
                                 round((time.monotonic()-started)*1000,2)))
                self.stop.wait(max(0,1/self.avatar["inference_hz"]-(time.monotonic()-started)))
        finally:
            estimator.close()

    def close(self):
        self.stop.set()
        for thread in self.threads:
            thread.join(timeout=15)
        alive = [t.name for t in self.threads if t.is_alive()]
        if alive:
            raise RuntimeError(f"장치 스레드 종료 지연: {alive}")
