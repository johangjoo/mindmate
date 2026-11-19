"""JPEG frames -> MediaPipe landmarks -> existing Python gesture detectors."""

import io
import math
import time
from dataclasses import asdict
from pathlib import Path

import mediapipe as mp
import numpy as np
from PIL import Image, UnidentifiedImageError

from gesture.gestures import detect_stop_sign
from gesture.gestures.stop_sign import palm_facing_score

MODEL_PATH = Path(__file__).parent / "models" / "hand_landmarker.task"
STOP_HOLD_MS = 3000
MAX_FRAME_GAP_MS = 500
# shortcut: 1% border margin, tune it if webcam trials reject too many fully visible hands.
FINGERTIP_FRAME_MARGIN = 0.01
FINGERTIP_INDICES = (4, 8, 12, 16, 20)
# shortcut: fixed direction threshold, tune it if angled palms are missed in webcam trials.
MIN_PALM_FACING_SCORE = 0.15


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
        self.stop_started_at = None

    def process(self, jpeg: bytes, timestamp_ms: int) -> dict:
        if not isinstance(timestamp_ms, int) or not 0 <= timestamp_ms < 2**53:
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
        result = self.detector.detect_for_video(
            mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), timestamp_ms,
        )
        if timestamp_ms - self.last_timestamp > MAX_FRAME_GAP_MS:
            self.stop_started_at = None
        self.last_timestamp = timestamp_ms
        points = result.hand_landmarks[0] if result.hand_landmarks else []
        if any(not math.isfinite(v) for p in points for v in (p.x, p.y, p.z)):
            points = []
        stop = asdict(detect_stop_sign(points))
        if stop["detected"] and any(
            not FINGERTIP_FRAME_MARGIN < coordinate < 1.0 - FINGERTIP_FRAME_MARGIN
            for index in FINGERTIP_INDICES
            for coordinate in (points[index].x, points[index].y)
        ):
            stop["detected"] = False
            stop["reason"] = "손끝이 화면 가장자리에 닿거나 화면 밖에 있습니다."
        if stop["detected"]:
            categories = result.handedness[0] if result.handedness else []
            handedness = categories[0].category_name if categories else ""
            height, width = rgb.shape[:2]
            facing_score = palm_facing_score(points, handedness, width / height)
            if facing_score is not None:
                stop["measurements"]["palm_facing_score"] = round(facing_score, 3)
            if facing_score is None or facing_score < MIN_PALM_FACING_SCORE:
                stop["detected"] = False
                stop["reason"] = (
                    "손등 방향"
                    if facing_score is not None and facing_score <= -MIN_PALM_FACING_SCORE
                    else "손바닥 방향 불확실"
                )
        if stop["detected"]:
            if self.stop_started_at is None:
                self.stop_started_at = timestamp_ms
            hold_ms = timestamp_ms - self.stop_started_at
            stop["measurements"]["hold_ms"] = hold_ms
            stop["detected"] = hold_ms >= STOP_HOLD_MS
            if not stop["detected"]:
                stop["reason"] = f"손바닥 유지 중 ({hold_ms / 1000:.3f}/3초)"
        else:
            self.stop_started_at = None
        return {
            "landmarks": [{"x": p.x, "y": p.y, "z": p.z} for p in points],
            "stop": stop,
            # Keep the disabled Hello result for the web interface.
            "hello": {
                "detected": False,
                "oscillations": 0,
                "horizontal_amplitude": 0.0,
                "reason": "현재 비활성화됨",
            },
            "processing_ms": round((time.perf_counter() - started) * 1000, 1),
        }

    def close(self):
        self.detector.close()
