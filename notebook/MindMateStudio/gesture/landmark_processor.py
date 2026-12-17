"""JPEG frames -> MediaPipe landmarks -> existing Python gesture detectors."""

import io
import math
import time
from dataclasses import asdict
from pathlib import Path

import mediapipe as mp
import numpy as np
from PIL import Image, UnidentifiedImageError

from gesture.gestures.stop_sign import classify_stop_pose

MODEL_PATH = Path(__file__).parent / "models" / "hand_landmarker.task"


class LandmarkProcessor:
    def __init__(self, model_path=MODEL_PATH):
        self.detector = mp.tasks.vision.HandLandmarker.create_from_options(
            mp.tasks.vision.HandLandmarkerOptions(
                base_options=mp.tasks.BaseOptions(model_asset_path=str(model_path)),
                running_mode=mp.tasks.vision.RunningMode.VIDEO,
                num_hands=1,
                min_hand_detection_confidence=0.65,
                min_hand_presence_confidence=0.65,
                min_tracking_confidence=0.65,
            )
        )
        self.last_timestamp = -1

    def process(self, jpeg: bytes, timestamp_ms: int) -> dict:
        if type(timestamp_ms) is not int or not 0 <= timestamp_ms < 2**53:
            raise ValueError("timestamp must be a non-negative safe integer")
        if timestamp_ms <= self.last_timestamp:
            raise ValueError("frame timestamps must increase")
        started = time.perf_counter()
        try:
            with Image.open(io.BytesIO(jpeg)) as image:
                if image.format != "JPEG" or not (1 <= image.width <= 1280 and 1 <= image.height <= 1280):
                    raise ValueError("JPEG dimensions must be at most 1280 x 1280")
                rgb = np.array(image.convert("RGB"))
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
            raise ValueError("invalid JPEG image") from error
        return self.process_rgb(rgb, timestamp_ms, started=started)

    def process_rgb(self, rgb: np.ndarray, timestamp_ms: int, *, started=None) -> dict:
        """Camera adapters can share RGB frames without JPEG encoding."""
        if type(timestamp_ms) is not int or not 0 <= timestamp_ms < 2**53:
            raise ValueError("timestamp must be a non-negative safe integer")
        if timestamp_ms <= self.last_timestamp:
            raise ValueError("frame timestamps must increase")
        if (rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3
                or not 1 <= rgb.shape[0] <= 1280 or not 1 <= rgb.shape[1] <= 1280):
            raise ValueError("expected RGB uint8 image, at most 1280 x 1280")
        started = time.perf_counter() if started is None else started
        result = self.detector.detect_for_video(
            mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), timestamp_ms,
        )
        self.last_timestamp = timestamp_ms
        points = result.hand_landmarks[0] if result.hand_landmarks else []
        if any(not math.isfinite(v) for p in points for v in (p.x, p.y, p.z)):
            points = []
        hands = result.handedness[0] if getattr(result, 'handedness', None) else []
        handedness = hands[0].category_name if hands else ''
        return {
            "landmarks": [{"x": p.x, "y": p.y, "z": p.z} for p in points],
            "stop": asdict(classify_stop_pose(points, handedness, image_size=(rgb.shape[1], rgb.shape[0]))),
            "processing_ms": round((time.perf_counter() - started) * 1000, 1),
        }

    def close(self):
        self.detector.close()
