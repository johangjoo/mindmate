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


def palm_facing_score(
    landmarks: Sequence[Any], handedness: str, aspect_ratio: float,
) -> float | None:
    if len(landmarks) < 21 or handedness not in ("Left", "Right"):
        return None

    wrist_x, wrist_y = _xy(landmarks[0])
    index_x, index_y = _xy(landmarks[5])
    middle_x, middle_y = _xy(landmarks[9])
    pinky_x, pinky_y = _xy(landmarks[17])
    cross = (
        (index_x - wrist_x) * (pinky_y - wrist_y)
        - (index_y - wrist_y) * (pinky_x - wrist_x)
    ) * aspect_ratio
    palm_size_squared = ((middle_x - wrist_x) * aspect_ratio) ** 2 + (middle_y - wrist_y) ** 2
    if palm_size_squared <= 1e-9:
        return None
    # In the incoming JPEG coordinates, a front-facing right palm has negative signed area.
    return cross / palm_size_squared * (-1 if handedness == "Right" else 1)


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
    straight = _angle(landmarks[mcp], landmarks[pip], landmarks[tip]) >= 155.0
    reaches_out = _distance(landmarks[tip], landmarks[0]) > (
        _distance(landmarks[pip], landmarks[0]) * 1.08
    )
    return straight and reaches_out


def detect_stop_sign(landmarks: Sequence[Any]) -> StopSignResult:
    """Detect an open-palm stop sign from one hand.

    A stop sign requires all four non-thumb fingers to be extended and the
    thumb to be straight. The thumb may rest beside the index finger.
    The score is a heuristic quality score, not a calibrated probability.
    """
    if len(landmarks) < 21:
        return StopSignResult(False, 0.0, "21개 손 랜드마크가 필요합니다.", {})

    wrist = landmarks[0]
    palm_size = max(_distance(wrist, landmarks[9]), 1e-6)
    fingers = [
        _finger_extended(landmarks, 5, 6, 8),
        _finger_extended(landmarks, 9, 10, 12),
        _finger_extended(landmarks, 13, 14, 16),
        _finger_extended(landmarks, 17, 18, 20),
    ]
    extended_count = sum(fingers)
    thumb_angle = _angle(landmarks[2], landmarks[3], landmarks[4])
    thumb_separation = _distance(landmarks[4], landmarks[5]) / palm_size
    thumb_length = _distance(landmarks[4], landmarks[2]) / palm_size
    thumb_straight = thumb_angle >= 145.0

    score = extended_count / 4.0 * 0.8 + float(thumb_straight) * 0.2
    detected = extended_count == 4 and thumb_straight
    failures = []
    if extended_count != 4:
        failures.append(f"다른 손가락 {extended_count}/4")
    if not thumb_straight:
        failures.append(f"엄지 각도 {thumb_angle:.0f}° (<145°)")
    reason = "손바닥 조건 통과" if detected else "미통과: " + ", ".join(failures)
    return StopSignResult(
        detected,
        round(score, 3),
        reason,
        {
            "extended_fingers": extended_count,
            "thumb_angle_deg": round(thumb_angle, 1),
            "thumb_separation_ratio": round(thumb_separation, 3),
            # Retain this projection-sensitive ratio for diagnostics, not classification.
            "thumb_length_ratio": round(thumb_length, 3),
        },
    )
