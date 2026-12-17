"""Rule-based stop-sign detector for MediaPipe hand landmarks.

The detector expects one hand represented by MediaPipe's 21 landmarks.  It
does not depend on OpenCV or MediaPipe itself, so recorded landmarks can be
used in tests without opening a camera.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence


@dataclass(frozen=True)
class StopSignResult:
    detected: bool
    confidence: float
    reason: str
    measurements: dict[str, float | int] = field(default_factory=dict)


def _xy(point: Any) -> tuple[float, float]:
    """Read MediaPipe image landmarks or ``(x, y)`` pairs."""
    if hasattr(point, "x") and hasattr(point, "y"):
        return float(point.x), float(point.y)
    return float(point[0]), float(point[1])


def _distance(a: Any, b: Any) -> float:
    ax, ay = _xy(a)
    bx, by = _xy(b)
    return math.hypot(ax - bx, ay - by)


def _angle(a: Any, b: Any, c: Any) -> float:
    ax, ay = _xy(a)
    bx, by = _xy(b)
    cx, cy = _xy(c)
    ba = (ax - bx, ay - by)
    bc = (cx - bx, cy - by)
    denominator = math.hypot(*ba) * math.hypot(*bc)
    if denominator <= 1e-9:
        return 0.0
    cosine = max(-1.0, min(1.0, (ba[0] * bc[0] + ba[1] * bc[1]) / denominator))
    return math.degrees(math.acos(cosine))


def _finger_extended(landmarks: Sequence[Any], mcp: int, pip: int, tip: int) -> bool:
    straight = _angle(landmarks[mcp], landmarks[pip], landmarks[tip]) >= 145.0
    reaches_out = _distance(landmarks[tip], landmarks[0]) > (
        _distance(landmarks[pip], landmarks[0]) * 1.04
    )
    return straight and reaches_out


def detect_stop_sign(
    landmarks: Sequence[Any], *, image_size: tuple[int, int] | None = None,
) -> StopSignResult:
    """Detect four extended fingers; ignore thumb posture and finger spacing.

    Slight bending is allowed. The score is a heuristic quality score,
    not a calibrated probability. Direction/boundary checks are applied by
    classify_stop_pose; the worker's StopGate alone owns the one-second hold.
    Pass image_size=(width, height) for MediaPipe's normalized x/y. Without it,
    coordinates must already have equal units (for example, image pixels).
    """
    if len(landmarks) != 21:
        return StopSignResult(False, 0.0, "21개 손 랜드마크가 필요합니다.", {})

    try:
        landmarks = [_xy(point) for point in landmarks]
    except (ValueError, TypeError, IndexError):
        return StopSignResult(False, 0.0, "잘못된 손 좌표", {})
    if not all(math.isfinite(v) for point in landmarks for v in point):
        return StopSignResult(False, 0.0, "유효하지 않은 손 좌표", {})
    # MediaPipe normalizes x/y by different dimensions. Angles need equal units.
    if image_size is not None:
        width, height = image_size
        if width <= 0 or height <= 0:
            raise ValueError("image dimensions must be positive")
        landmarks = [(x * width, y * height) for x, y in landmarks]
        if _distance(landmarks[0], landmarks[9]) < min(width, height) * 0.04:
            return StopSignResult(False, 0.0, "손이 너무 작습니다.", {})

    palm_width = _distance(landmarks[5], landmarks[17])
    if palm_width <= 1e-6:
        return StopSignResult(False, 0.0, "손 너비를 확인할 수 없습니다.", {})
    fingers = [
        _finger_extended(landmarks, 5, 6, 8),
        _finger_extended(landmarks, 9, 10, 12),
        _finger_extended(landmarks, 13, 14, 16),
        _finger_extended(landmarks, 17, 18, 20),
    ]
    extended_count = sum(fingers)
    detected = extended_count == 4
    reason = "네 손가락 펴짐" if detected else f"펴진 손가락 {extended_count}/4"
    return StopSignResult(detected, round(extended_count / 4.0, 3), reason,
                          {"extended_fingers": extended_count})


FINGERTIP_INDICES = (8, 12, 16, 20)  # Thumb excluded, including the boundary test.
FINGERTIP_FRAME_MARGIN = 0.01
MIN_PALM_FACING_SCORE = 0.15


def palm_facing_score(landmarks: Sequence[Any], handedness: str, aspect_ratio: float) -> float | None:
    """CJS d6928f1 signed area rule in the incoming, unflipped image coordinates."""
    if len(landmarks) != 21 or handedness not in ("Left", "Right"):
        return None
    if not math.isfinite(aspect_ratio) or aspect_ratio <= 0:
        return None
    try:
        wx, wy = _xy(landmarks[0])
        ix, iy = _xy(landmarks[5])
        mx, my = _xy(landmarks[9])
        px, py = _xy(landmarks[17])
    except (ValueError, TypeError, IndexError):
        return None
    if not all(math.isfinite(v) for v in (wx, wy, ix, iy, mx, my, px, py)):
        return None
    cross = ((ix-wx)*(py-wy) - (iy-wy)*(px-wx)) * aspect_ratio
    size = ((mx-wx)*aspect_ratio)**2 + (my-wy)**2
    if size <= 1e-9:
        return None
    return cross / size * (-1 if handedness == "Right" else 1)


def classify_stop_pose(landmarks: Sequence[Any], handedness: str, *, image_size: tuple[int, int]) -> StopSignResult:
    """Frame-level candidate: four fingers, visible fingertips, front-facing palm."""
    shape = detect_stop_sign(landmarks, image_size=image_size)
    if not shape.detected:
        return shape
    for index in FINGERTIP_INDICES:
        if any(not FINGERTIP_FRAME_MARGIN < v < 1-FINGERTIP_FRAME_MARGIN for v in _xy(landmarks[index])):
            return StopSignResult(False, shape.confidence, "손끝이 화면 경계 밖에 있습니다.",
                                  dict(shape.measurements, clipped=True))
    score = palm_facing_score(landmarks, handedness, image_size[0]/image_size[1])
    measurements = dict(shape.measurements)
    if score is not None:
        measurements['palm_facing_score'] = round(score, 3)
    if score is None or score < MIN_PALM_FACING_SCORE:
        reason = "손등 방향" if score is not None and score <= -MIN_PALM_FACING_SCORE else "손바닥 방향 불확실"
        return StopSignResult(False, shape.confidence, reason, measurements)
    return StopSignResult(True, shape.confidence, "손바닥 조건 통과", measurements)
