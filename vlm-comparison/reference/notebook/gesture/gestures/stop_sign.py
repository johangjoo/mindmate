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
    """Detect four extended, loosely joined fingers; ignore thumb posture.

    Slight bending and spacing are allowed, but a widely splayed hand is not
    a stop sign. Lateral spacing is measured across the fingers, so different
    finger lengths do not count as separation. The score is a heuristic
    quality score, not a calibrated probability.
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
    # Use the four fingers' mean direction; no thumb landmark participates.
    bases, tips = (5, 9, 13, 17), (8, 12, 16, 20)
    dx = sum(landmarks[t][0] - landmarks[b][0] for b, t in zip(bases, tips))
    dy = sum(landmarks[t][1] - landmarks[b][1] for b, t in zip(bases, tips))
    length = math.hypot(dx, dy)
    if length <= 1e-6:
        return StopSignResult(False, 0.0, "손가락 방향을 확인할 수 없습니다.", {})
    lateral = [(-dy * landmarks[t][0] + dx * landmarks[t][1]) / length for t in tips]
    max_gap = max(abs(a - b) for a, b in zip(lateral, lateral[1:])) / palm_width
    span = (max(lateral) - min(lateral)) / palm_width
    # A relaxed joined hand need not have perfectly touching fingertips.
    fingers_together = max_gap <= 0.55 and span <= 1.35
    score = extended_count / 4.0 * 0.7 + float(fingers_together) * 0.3
    detected = extended_count == 4 and fingers_together
    failures = []
    if extended_count != 4:
        failures.append(f"다른 손가락 {extended_count}/4")
    if not fingers_together:
        failures.append(f"손가락 벌림 간격 {max_gap:.2f}/전체 {span:.2f}")
    reason = "네 손가락 모음 조건 통과" if detected else "미통과: " + ", ".join(failures)
    return StopSignResult(
        detected,
        round(score, 3),
        reason,
        {
            "extended_fingers": extended_count,
            "max_finger_gap_ratio": round(max_gap, 3),
            "finger_span_ratio": round(span, 3),
        },
    )
