"""관측과 추론을 분리한 최소 출력 계약. 비정상 출력은 보류로 기록한다."""
import json
from typing import Any

STATES = ('WORKING', 'RESTING', 'UNCERTAIN')
WORK_CUES = ('keyboard_contact', 'mouse_contact', 'writing_contact', 'reading_material', 'none', 'unknown')
REST_CUES = ('reclined_away', 'head_resting_away', 'stretching_away', 'none', 'unknown')
SCENARIOS = ('typing', 'mouse', 'reading_writing', 'thinking', 'work_to_rest', 'rest', 'rest_to_work', 'occluded')


def parse_prediction(raw: str, *, evidence_only: bool = False) -> dict[str, Any]:
    """필드 누락/문자열 bool 등을 무관측으로 처리한다. 자유문에서 상태를 추측하지 않는다."""
    try:
        text = raw.strip()
        if text.startswith('```') and text.endswith('```'):
            text = text.split('\n', 1)[1].rsplit('```', 1)[0]
        obj = json.loads(text)
        if not isinstance(obj, dict):
            raise ValueError('object required')
        if evidence_only:
            if any(type(obj.get(k)) is not bool for k in ('person_visible', 'hands_visible', 'conflicting')):
                raise ValueError('boolean required')
            if obj.get('work_cue') not in WORK_CUES or obj.get('rest_cue') not in REST_CUES:
                raise ValueError('cue invalid')
        elif obj.get('state') not in STATES or not isinstance(obj.get('evidence'), str):
            raise ValueError('prediction invalid')
        obj['error'] = None
        return obj
    except (ValueError, TypeError, IndexError):
        return dict(state='UNCERTAIN', error='invalid_output')
