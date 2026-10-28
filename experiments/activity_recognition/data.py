"""인간 라벨 검증, 분할 누출 차단, 미래를 보지 않는 프레임 선택."""
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from .schema import STATES, SCENARIOS


def sha256(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def load_manifest(path: Path) -> dict[str, Any]:
    """참가자/원본 녹화/동일 바이트가 다른 split에 있으면 실행 전에 거부한다."""
    doc = json.loads(path.read_text(encoding='utf-8-sig'))
    if doc.get('schema_version') != 1 or not doc.get('sessions'):
        raise ValueError('schema_version=1 and nonempty sessions required')
    owners: dict[tuple[str, str], str] = {}
    sessions = set()
    for session in doc['sessions']:
        split = session.get('split')
        if split not in ('train', 'validation', 'test', 'pilot'):
            raise ValueError('invalid split')
        sid = session.get('session_id')
        if not isinstance(sid, str) or not sid or sid in sessions:
            raise ValueError('unique session_id required')
        sessions.add(sid)
        for field in ('participant_id', 'recording_id'):
            value = session.get(field)
            if not isinstance(value, str) or not value:
                raise ValueError(f'{field} required')
            key = (field, value)
            if key in owners and owners[key] != split:
                raise ValueError(f'split leakage: {field}')
            owners[key] = split
        previous = -1.0
        if not session.get('frames'):
            raise ValueError('nonempty frames required')
        for frame in session['frames']:
            t = frame.get('timestamp')
            if type(t) not in (int, float) or not math.isfinite(t) or t < 0 or t <= previous:
                raise ValueError('timestamps must be finite, increasing and nonnegative')
            previous = t
            actual = frame.get('actual')
            if actual is not None and actual not in STATES[:2]:
                raise ValueError('actual must be WORKING/RESTING/null, never UNCERTAIN')
            if actual is not None and frame.get('participant_confirmed') is not True:
                raise ValueError('actual must be participant_confirmed')
            if frame.get('visual_label') is not None:
                if frame['visual_label'] not in STATES or not frame.get('visual_annotator'):
                    raise ValueError('visual_label requires a human visual_annotator')
            if frame.get('scenario') not in (*SCENARIOS, 'unspecified'):
                raise ValueError('invalid scenario')
            image = (path.parent / frame['path']).resolve()
            if not image.is_relative_to(path.parent.resolve()):
                raise ValueError('image path escapes dataset directory')
            if not image.is_file():
                raise ValueError(f'image path missing: {frame["path"]}')
            digest = sha256(image)
            if frame.get('sha256') not in (None, digest):
                raise ValueError('image sha256 mismatch')
            key = ('sha256', digest)
            if key in owners and owners[key] != split:
                raise ValueError('split leakage: identical image')
            owners[key] = split
            frame['sha256'] = digest
            frame['_path'] = str(image)
        if session.get('label_contract') == 'participant_segments_v1':
            # 기존 수동 manifest 계약은 유지하고 자동 수집의 정답만 승인 구간과 대조한다.
            from .guided_labels import build_manifest
            source=dict(session,segments=session['reviewed_segments'])
            expected=build_manifest(source,margin_s=session['transition_margin_s'])['sessions'][0]
            for actual_frame,checked in zip(session['frames'],expected['frames']):
                for key in ('actual','participant_confirmed','confirmed_activity','transition_uncertain','evaluation_eligible','scenario'):
                    if actual_frame.get(key)!=checked[key]:
                        raise ValueError('frame label disagrees with participant review: '+key)
            if session.get('confirmed_transitions')!=expected['confirmed_transitions']:
                raise ValueError('transition disagrees with participant review')
    return doc


def causal_window(frames: list[dict], timestamp: float, *, count: int, interval_s: float) -> list[dict]:
    """목표 시각과 가장 가까운 과거 프레임. 현재 판단 시점 이후는 절대로 쓰지 않는다."""
    if count < 1 or interval_s <= 0:
        raise ValueError('positive count and interval required')
    selected = []
    for i in reversed(range(count)):
        target = timestamp - i * interval_s
        candidates = [f for f in frames if abs(f['timestamp']-target) <= interval_s*.55
                      and f['timestamp'] <= timestamp]
        if not candidates:
            return []
        frame = min(candidates, key=lambda f: abs(f['timestamp']-target))
        if selected and frame['timestamp'] <= selected[-1]['timestamp']:
            return []
        selected.append(frame)
    return selected
