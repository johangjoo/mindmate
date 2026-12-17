"""Notebook diagnostic contract. This does not authorize reminders."""
import math

from proactive.intent_protocol import unique_pairs

VARIANTS = ('v1', 'v2', 'j', 'v2_legacy', 'v3', 'v3_5')
SCHEMA = 1


def validate_benchmark_request(data):
    if not isinstance(data, dict) or set(data) != {'request_id', 'variant', 'frames'}:
        raise ValueError('invalid_request')
    rid, variant, frames = data['request_id'], data['variant'], data['frames']
    if not isinstance(rid, str) or not 1 <= len(rid) <= 80:
        raise ValueError('invalid_request_id')
    if variant not in VARIANTS:
        raise ValueError('invalid_variant')
    if not isinstance(frames, list) or len(frames) != (1 if variant == 'v1' else 3):
        raise ValueError('invalid_frame_count')
    for frame in frames:
        if not isinstance(frame, dict) or set(frame) != {'timestamp', 'jpeg'}:
            raise ValueError('invalid_frame')
        t = frame['timestamp']
        if type(t) not in (int, float) or not math.isfinite(t):
            raise ValueError('invalid_timestamp')
        if not isinstance(frame['jpeg'], str) or not 1 <= len(frame['jpeg']) <= 800000:
            raise ValueError('invalid_jpeg')
    if variant != 'v1':
        # PhotoRound anchors both target slots to its first fresh capture. Do not
        # re-anchor to the final capture: two valid +/- .25s offsets can differ
        # by .5s relative to each other. Keep the legacy intent contract separate.
        if any(abs(frame['timestamp'] - frames[0]['timestamp'] - index*5) > .250001
               for index, frame in enumerate(frames)):
            raise ValueError('invalid_frame_offsets')
    return variant, frames


def parse_v1(raw):
    import json
    data = json.loads(raw, object_pairs_hook=unique_pairs)
    keys = {'scene', 'visible_actions', 'rest_evidence', 'work_evidence',
            'rest_candidate', 'ambiguous', 'person_present', 'person_count'}
    if not isinstance(data, dict) or set(data) != keys:
        raise ValueError('invalid_v1_fields')
    if not isinstance(data['scene'], str) or not data['scene'].strip() or len(data['scene']) > 1000:
        raise ValueError('invalid_scene')
    for key in ('visible_actions', 'rest_evidence', 'work_evidence'):
        items = data[key]
        if not isinstance(items, list) or len(items) > 12 or any(
                not isinstance(s, str) or not s.strip() or len(s) > 500 for s in items):
            raise ValueError('invalid_evidence')
    if any(type(data[k]) is not bool for k in ('rest_candidate', 'ambiguous', 'person_present')):
        raise ValueError('invalid_boolean')
    count = data['person_count']
    if type(count) is not int or not 0 <= count <= 100 or bool(count) != data['person_present']:
        raise ValueError('invalid_person_count')
    allowed = (count == 1 and data['person_present'] and not data['ambiguous']
               and data['rest_candidate'] and bool(data['rest_evidence'])
               and bool(data['visible_actions']) and not data['work_evidence'])
    return data, bool(allowed)


def parse_v2_legacy(raw):
    """Five-field rest-only parser and consistency gate from YSI 6ef6567.

    Preserve observations/decision even when the old bridge's review issues
    prevent permission. Malformed output is an error, not a WAIT observation.
    The shared parser has identical behavior for five fields, but also accepts
    attention for current V2; reject that extension before calling it here.
    """
    import json
    from proactive.ysi_intent import parse_intent

    if not isinstance(raw, str) or len(raw) > 16000:
        raise ValueError('invalid_legacy_response_size')
    data = json.loads(raw, object_pairs_hook=unique_pairs)
    if not isinstance(data, dict) or set(data) != {'past', 'now', 'intent', 'decision', 'reason'}:
        raise ValueError('invalid_legacy_fields')
    parsed = parse_intent(raw)
    if parsed.error:
        raise ValueError('invalid_legacy_output')
    blocking = {'review_engaged_ask', 'review_unknown_ask', 'review_ending_ask', 'length_contract'}
    allowed = parsed.decision == 'ASK_PERMISSION' and not blocking.intersection(parsed.issues)
    return parsed.prediction(), bool(allowed), list(parsed.issues)
