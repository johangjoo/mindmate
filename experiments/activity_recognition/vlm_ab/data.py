"""촬영 원본과 사람 라벨을 분리하고 시행별 과거 프레임만 선택한다."""
import json
import math
from pathlib import Path

from ..backend import ROOT
from ..data import sha256
from .schema import ACTIVITIES,DECISIONS,TRANSITIONS


def local_path(path: str | Path) -> Path:
    resolved=Path(path).resolve()
    if not resolved.is_relative_to(ROOT.resolve()) or resolved==ROOT.resolve():
        raise ValueError('path must be inside experiments/activity_recognition')
    return resolved


def history_frames(frames: list[dict], current: dict, *, count: int = 4, interval_s: float = 2) -> list[dict]:
    if count not in (3,4,5) or not math.isfinite(interval_s) or interval_s<=0:
        raise ValueError('3-5 observations and positive finite interval required')
    selected=[]
    for i in range(count,0,-1):
        target=current['timestamp']-i*interval_s
        candidates=[f for f in frames if f['trial']==current['trial'] and f.get('capture_valid',True)
                    and f['timestamp']<current['timestamp'] and abs(f['timestamp']-target)<=interval_s*.55]
        if not candidates:
            return []
        frame=min(candidates,key=lambda f:abs(f['timestamp']-target))
        if selected and frame['timestamp']<=selected[-1]['timestamp']:
            return []
        selected.append(frame)
    return selected


def validate_truth(truth: dict) -> None:
    for key,values in [('activity_state',ACTIVITIES),('activity_transition',TRANSITIONS),('decision',DECISIONS)]:
        if truth.get(key) is not None and truth[key] not in values:
            raise ValueError('invalid truth '+key)
    if truth.get('activity_state') is not None or truth.get('activity_transition') is not None:
        if not truth.get('activity_annotator') or truth.get('activity_source')!='human_video_review':
            raise ValueError('activity labels require human video review')
    if truth.get('decision') is not None or truth.get('decision_uncertain'):
        if not truth.get('decision_annotator') or truth.get('decision_source') not in ('participant_rating','predefined_rubric'):
            raise ValueError('decision requires participant rating or explicit rubric')
        if truth.get('decision_source')=='predefined_rubric' and not truth.get('decision_rubric'):
            raise ValueError('decision rubric text required')
    if truth.get('decision_uncertain') and truth.get('decision') is not None:
        raise ValueError('uncertain decision truth must be null')
    if truth.get('intent'):
        if not truth.get('intent_annotator') or truth.get('intent_source') not in ('participant_statement','confirmed_assigned_task'):
            raise ValueError('intent requires participant statement or confirmed task')


def prepare_session(folder: Path, *, offset_s: float = 4, history_count: int = 4) -> dict:
    """각 시행 target 안내 4초 후 가장 가까운 프레임을 고정 endpoint로 만든다."""
    folder=local_path(folder)
    if not math.isfinite(offset_s) or offset_s<0:
        raise ValueError('finite nonnegative offset required')
    session=json.loads((folder/'session.json').read_text(encoding='utf-8-sig'))
    if session.get('status') not in ('recorded_pending_review','reviewed'):
        raise ValueError('completed recording required')
    for name,key in [('recording.avi','video_sha256'),('video_timestamps.jsonl','timestamps_sha256')]:
        if not session.get(key) or sha256(folder/name)!=session[key]:
            raise ValueError('recording hash mismatch: '+name)
    plan=session['plan']
    cues=session['cues']
    if not all('ab_trial' in p for p in plan):
        raise ValueError('not a VLM A/B collection plan')
    frames=[]
    for source in session['frames']:
        t=source['timestamp']
        index=next((i for i,c in enumerate(cues) if c['cue_start']<=t<c['cue_end']),None)
        if index is None:
            continue
        image=(folder/source['path']).resolve()
        if not image.is_relative_to(folder) or sha256(image)!=source['sha256']:
            raise ValueError('image path/hash mismatch')
        frames.append(dict(source,trial=plan[index]['ab_trial'],_path=str(image)))
    cases=[]
    excluded=[]
    for i,step in enumerate(plan):
        if step['ab_phase']!='target':
            continue
        trial=step['ab_trial']
        if i>=len(cues):
            excluded.append(dict(trial=trial,reason='incomplete_trial' if i-1<len(cues) else 'not_recorded'))
            continue
        cue=cues[i]
        available=[f for f in frames if f['trial']==trial and cue['cue_start']<=f['timestamp']<cue['cue_end']]
        if not cue.get('completed') or not available:
            excluded.append(dict(trial=trial,reason='incomplete_trial'))
            continue
        frame=min(available,key=lambda f:abs(f['timestamp']-(cue['cue_start']+offset_s)))
        if abs(frame['timestamp']-(cue['cue_start']+offset_s))>1.1 or not frame.get('capture_valid',True):
            excluded.append(dict(trial=trial,reason='missing_or_invalid_endpoint'))
            continue
        if len(history_frames(frames,frame,count=history_count))!=history_count:
            excluded.append(dict(trial=trial,reason='insufficient_causal_history'))
            continue
        cases.append(dict(case_id=session['session_id']+':'+trial,trial=trial,scenario=step['ab_scenario'],
            repeat=step['ab_repeat'],participant_id=session['participant_id'],frame=frame,truth={},
            baseline_start=cues[i-1]['cue_start'],target_start=cue['cue_start'],target_end=cue['cue_end']))
    return dict(schema_version=1,source_session=str(folder/'session.json'),session_sha256=sha256(folder/'session.json'),
        context='bedroom_simulating_living_room',frames=frames,cases=cases,excluded=excluded,
        planned_trials=len(plan)//2,history_count=history_count,offset_s=offset_s,labels_blind_to_predictions=True)


def load_dataset(path: Path) -> dict:
    path=local_path(path)
    doc=json.loads(path.read_text(encoding='utf-8-sig'))
    if doc.get('schema_version')!=1 or not doc.get('cases'):
        raise ValueError('nonempty schema_version=1 dataset required')
    if doc.get('source_session'):
        source=local_path(doc['source_session'])
        if sha256(source)!=doc.get('session_sha256'):
            raise ValueError('source session changed after preparation')
        session=json.loads(source.read_text(encoding='utf-8-sig'))
        for name,key in [('recording.avi','video_sha256'),('video_timestamps.jsonl','timestamps_sha256')]:
            if sha256(source.parent/name)!=session.get(key):
                raise ValueError('source recording changed after preparation')
    ids=set()
    previous={}
    for frame in doc['frames']:
        timestamp=frame['timestamp']
        if type(timestamp) not in (int,float) or not math.isfinite(timestamp) or timestamp<0 or timestamp<=previous.get(frame['trial'],-1):
            raise ValueError('frames must have finite increasing unique times per trial')
        previous[frame['trial']]=timestamp
        image=local_path(frame['_path'])
        if sha256(image)!=frame['sha256']:
            raise ValueError('image changed after preparation')
    frame_keys={(f['trial'],f['timestamp'],f['sha256']) for f in doc['frames']}
    for case in doc['cases']:
        if case['case_id'] in ids:
            raise ValueError('duplicate case id')
        ids.add(case['case_id'])
        f=case['frame']
        if not f.get('capture_valid',True) and not case.get('excluded'):
            raise ValueError('invalid capture cannot be an included endpoint')
        if (f['trial'],f['timestamp'],f['sha256']) not in frame_keys or case['trial']!=f['trial']:
            raise ValueError('endpoint does not match source frame')
        if sha256(local_path(f['_path']))!=f['sha256']:
            raise ValueError('endpoint image hash mismatch')
        validate_truth(case.get('truth',{}))
    return doc
