"""Device/PC frame contract; no experiment, GPU or hardware imports."""
import math

MAX_REQUEST_BYTES = 4 * 1024 * 1024
MAX_RESPONSE_BYTES = 65536
MAX_FRAME_EDGE = 640
SCORE_POLICIES = ('score_v3', 'score_v3_5')
POLICIES = ('rest_only', 'focus_aware', *SCORE_POLICIES)


def unique_pairs(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_key')
        result[key] = value
    return result


def validate_frames(frames: list[dict]) -> None:
    if not isinstance(frames, list) or len(frames) != 3:
        raise ValueError('three_frames_required')
    times = [f['timestamp'] for f in frames]
    if any(type(t) not in (float, int) or not math.isfinite(t) for t in times):
        raise ValueError('invalid_timestamp')
    if any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError('unordered_frames')
    window = min((5, 10), key=lambda w: abs(times[-1] - times[0] - w))
    middle = min((window / 2, 1), key=lambda m: abs(times[-1] - times[1] - m))
    if any(abs(t - times[-1] - d) > .25 for t, d in zip(times, (-window, -middle, 0))):
        raise ValueError('invalid_frame_offsets')
