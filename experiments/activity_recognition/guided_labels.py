"""구간 승인에서만 정답을 생성한다. 예정 활동/pseudo label은 정답의 근거가 아니다."""
import copy
import csv
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import uuid

from .capture import save_manifest
from .schema import SCENARIOS


def _number(value: float) -> bool:
    return type(value) in (int,float) and math.isfinite(value)


def validate_review(session: dict) -> None:
    """승인 구간은 유한한 세션 범위 안에서 서로 겹치지 않아야 한다."""
    duration=session['duration_s']
    if not _number(duration) or duration <= 0:
        raise ValueError('invalid session duration')
    approved=[]
    ids=set()
    for segment in session['segments']:
        if segment['id'] in ids:
            raise ValueError('duplicate segment id')
        ids.add(segment['id'])
        if segment['status'] not in ('pending','approved','excluded'):
            raise ValueError('invalid review status')
        if segment['status']!='approved':
            continue
        start,end=segment['confirmed_start'],segment['confirmed_end']
        if not all(_number(v) for v in (start,end)) or not 0 <= start < end <= duration:
            raise ValueError('confirmed interval outside recording')
        if segment.get('actual') not in ('WORKING','RESTING') or not segment.get('reviewer'):
            raise ValueError('approved segment requires participant confirmation/reviewer')
        if segment.get('scenario') not in SCENARIOS:
            raise ValueError('invalid scenario')
        approved.append(segment)
    approved.sort(key=lambda s:s['confirmed_start'])
    if any(a['confirmed_end']>b['confirmed_start'] for a,b in zip(approved,approved[1:])):
        raise ValueError('approved intervals overlap')
    for invalid in session.get('invalid_intervals',[]):
        if not all(_number(invalid[k]) for k in ('start','end')) or not 0<=invalid['start']<invalid['end']:
            raise ValueError('invalid quality interval')


def approve_segment(session: dict, segment_id: str, *, actual: str, start: float, end: float,
                    reviewer: str, scenario: str | None = None, notes: str = '') -> None:
    """참가자 확인을 받은 UI에서 호출. 검증 실패 시 기존 승인 내용을 변경하지 않는다."""
    if not reviewer.strip():
        raise ValueError('reviewer required')
    candidate=copy.deepcopy(session)
    selected=next(s for s in candidate['segments'] if s['id']==segment_id)
    selected.update(actual=actual,confirmed_start=start,confirmed_end=end,status='approved',
                    reviewer=reviewer,notes=notes,reviewed_at=datetime.now(timezone.utc).isoformat(),
                    label_source='participant_segment_review')
    if scenario is not None:
        selected['scenario']=scenario
    validate_review(candidate)
    candidate.setdefault('review_history',[]).append(copy.deepcopy(selected))
    session.update(candidate)


def exclude_segment(session: dict, segment_id: str, *, reviewer: str, notes: str = '') -> None:
    if not reviewer.strip():
        raise ValueError('reviewer required')
    selected=next(s for s in session['segments'] if s['id']==segment_id)
    selected.update(status='excluded',actual=None,reviewer=reviewer,notes=notes,
                    reviewed_at=datetime.now(timezone.utc).isoformat())
    session.setdefault('review_history',[]).append(copy.deepcopy(selected))


def split_segment(session: dict, segment_id: str, timestamp: float) -> None:
    index=next(i for i,s in enumerate(session['segments']) if s['id']==segment_id)
    original=session['segments'][index]
    if not _number(timestamp) or not original['confirmed_start']<timestamp<original['confirmed_end']:
        raise ValueError('split must be inside interval')
    left,right=copy.deepcopy(original),copy.deepcopy(original)
    left['confirmed_end'],right['confirmed_start']=timestamp,timestamp
    for segment in (left,right):
        segment.update(id=uuid.uuid4().hex[:12],parent_id=segment_id,status='pending',actual=None)
        for key in ('reviewer','reviewed_at','label_source'):
            segment.pop(key,None)
    session['segments'][index:index+1]=[left,right]
    session.setdefault('review_history',[]).append(dict(action='split',original=original,timestamp=timestamp))


def build_manifest(session: dict, *, margin_s: float = 2) -> dict:
    """시각 기준 자동 결합. 경계/카메라 무효 프레임은 확인 활동과 평가용 actual을 분리한다."""
    validate_review(session)
    if not _number(margin_s) or margin_s < 0:
        raise ValueError('nonnegative transition margin required')
    approved=sorted([s for s in session['segments'] if s['status']=='approved'],key=lambda s:s['confirmed_start'])
    invalid=session.get('invalid_intervals',[])
    spans=[]
    for segment in approved:
        if spans and spans[-1]['actual']==segment['actual'] and abs(spans[-1]['confirmed_end']-segment['confirmed_start'])<=1e-6:
            spans[-1]['confirmed_end']=segment['confirmed_end']
        else:
            spans.append(dict(segment))
    boundaries={s[k] for s in spans for k in ('confirmed_start','confirmed_end') if 0<s[k]<session['duration_s']}
    transitions=[]
    for before,after in zip(spans,spans[1:]):
        t=after['confirmed_start']
        if abs(before['confirmed_end']-t)>1e-6 or before['actual']==after['actual']:
            continue
        valid=not any(i['start']<=t<i['end'] for i in invalid)
        transitions.append(dict(timestamp=t,from_state=before['actual'],to_state=after['actual'],
            valid_until=after['confirmed_end'],participant_confirmed=True,valid_for_evaluation=valid,
            label_source='participant_segment_review',boundary_uncertainty_s=margin_s))
    frames=[]
    cues=session.get('cues',session['segments'])
    for source in session.get('frames',[]):
        frame=copy.deepcopy(source)
        t=frame['timestamp']
        confirmed=next((s for s in approved if s['confirmed_start']<=t<s['confirmed_end']),None)
        planned=next((s for s in cues if s['cue_start']<=t<s['cue_end']),None)
        reasons=[i['reason'] for i in invalid if i['start']<=t<i['end']]
        valid=frame.get('capture_valid',True) and not reasons
        boundary=any(abs(t-b)<=margin_s for b in boundaries) if margin_s else False
        eligible=confirmed is not None and valid and not boundary
        exclusion=('invalid_capture' if not valid else 'transition_boundary' if boundary else
                   'unconfirmed_activity' if confirmed is None else None)
        frame.update(actual=confirmed['actual'] if eligible else None,participant_confirmed=eligible,
            confirmed_activity=confirmed['actual'] if confirmed else None,planned_activity=planned['planned_activity'] if planned else None,
            scenario=confirmed['scenario'] if confirmed else planned['scenario'] if planned else 'unspecified',
            label_source='participant_segment_review' if eligible else None,visual_label=None,
            capture_valid=bool(valid),quality_reasons=reasons or frame.get('quality_reasons',[]),
            transition_uncertain=boundary,evaluation_eligible=eligible,exclusion_reason=exclusion,
            segment_id=confirmed['id'] if confirmed else None)
        frames.append(frame)
    out=dict(session_id=session['session_id'],participant_id=session['participant_id'],recording_id=session['recording_id'],
        split=session.get('split','pilot'),frames=frames,confirmed_transitions=transitions,
        reviewed_segments=copy.deepcopy(session['segments']),invalid_intervals=copy.deepcopy(invalid),
        transition_margin_s=margin_s,video=session.get('video','recording.avi'),
        duration_s=session['duration_s'],cues=copy.deepcopy(cues),
        video_sha256=session.get('video_sha256'),timestamps_sha256=session.get('timestamps_sha256'),
        timestamp_source='monotonic_camera_receive',label_contract='participant_segments_v1')
    return dict(schema_version=1,collection='guided_video',sessions=[out])


def export_review(folder: Path, session: dict, *, margin_s: float = 2) -> Path:
    """매번 새 revision으로 export한다. manifest를 마지막에 발행해 기존 평가 입력을 보존한다."""
    from .data import load_manifest,sha256
    for key,filename in [('video_sha256',session.get('video','recording.avi')),('timestamps_sha256','video_timestamps.jsonl')]:
        if session.get(key) and sha256(folder/filename)!=session[key]:
            raise ValueError('source video/timestamps changed; review and re-extract required')
    doc=build_manifest(session,margin_s=margin_s)
    if not doc['sessions'][0]['frames']:
        raise ValueError('no extracted frames; recover/extract recording first')
    revision=uuid.uuid4().hex[:12]
    doc['review_revision']=revision
    candidate=folder/f'.manifest_{revision}.tmp.json'
    try:
        save_manifest(candidate,doc)
        load_manifest(candidate)
        save_manifest(folder/f'labels_{revision}.json',dict(review_revision=revision,
            session_id=session['session_id'],recording_id=session['recording_id'],participant_id=session['participant_id'],
            segments=session['segments'],confirmed_transitions=doc['sessions'][0]['confirmed_transitions'],
            invalid_intervals=session.get('invalid_intervals',[]),review_history=session.get('review_history',[])))
        for prefix,rows in [('segments',session['segments']),('frames',doc['sessions'][0]['frames'])]:
            rows=[dict(r,session_id=session['session_id'],recording_id=session['recording_id'],participant_id=session['participant_id']) for r in rows]
            fields=sorted({k for r in rows for k in r})
            with (folder/f'{prefix}_{revision}.csv').open('w',encoding='utf-8-sig',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=fields)
                writer.writeheader()
                writer.writerows({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else v for k,v in r.items()} for r in rows)
        manifest=folder/f'manifest_{revision}.json'
        candidate.replace(manifest)
        return manifest
    finally:
        candidate.unlink(missing_ok=True)
