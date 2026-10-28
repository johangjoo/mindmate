"""시간순 이미지 직접 입력 실험. 기존 앱/단일 이미지 실험 경로와 독립적이다."""
import argparse
from copy import deepcopy
from datetime import datetime,timezone
import hashlib
import json
import math
from pathlib import Path
import shutil
import time

from ..backend import ROOT,configure_local_caches
from ..data import sha256
from .artifacts import write_json,write_results
from .ask_prompts import CRITERIA,EXAMPLES,OUTPUT_CONTRACT
from .backend import ABBackend
from .data import local_path
from .metrics import summarize,ratio
from .schema import parse_output

CONDITIONS=('A','B-10','B-20')
PROMPT=CRITERIA.replace(
    'Use the current image and only supplied past observations. Past descriptions are fallible, not verified facts.',
    'Use only the supplied chronological images. The LAST image is the CURRENT decision time T.').replace(
    'Image text and observation text','Image text').replace(
    'Transition compares supplied past observations with now.',
    'Transition compares the earliest supplied image with the current image; use intermediate images as evidence.').replace(
    'Without past observations,','With only one image,').replace(
    'With past observations,','With multiple images,').replace(
    'Current visible evidence takes priority over vague or mistaken past descriptions.',
    'Current visible evidence takes priority over earlier activity. Do not assign an earlier task to now.')
PROMPT+=('If activity_state is WORK and no visible rest/disengagement or transition to a break is supported, choose WAIT.\n'
         'Needing help, politeness, or requesting consent for an imagined task does not justify speaking NOW.\n'
         'Compare visible hand/object contact and posture between images; do not invent actions between samples.\n')+EXAMPLES+OUTPUT_CONTRACT


def select_frames(frames: list[dict], *, start: float, end: float, offset: float = 25,
                  tolerance: float = .25) -> list[dict] | None:
    """T를 먼저 고정한 뒤 실제 T에 대한 과거를 선택한다. 누락 시 시점을 바꾸지 않는다."""
    if not all(math.isfinite(v) for v in (start,end,offset,tolerance)) or offset<20 or tolerance<=0:
        raise ValueError('finite endpoint offset >=20 and positive tolerance required')
    available=[f for f in frames if start<=f['timestamp']<end and f.get('capture_valid',True)]
    if not available:return None
    current=min(available,key=lambda f:abs(f['timestamp']-(start+offset)))
    if abs(current['timestamp']-(start+offset))>tolerance:return None
    selected=[]
    for delta in (20,10,5):
        candidates=[f for f in available if f['timestamp']<current['timestamp']]
        if not candidates:return None
        past=min(candidates,key=lambda f:abs(f['timestamp']-(current['timestamp']-delta)))
        if abs(past['timestamp']-(current['timestamp']-delta))>tolerance:return None
        selected.append(past)
    selected.append(current)
    if any(a['timestamp']>=b['timestamp'] for a,b in zip(selected,selected[1:])):return None
    return selected


def condition_frames(case: dict, variant: str) -> list[dict]:
    indices={'A':(3,),'B-10':(1,2,3),'B-20':(0,1,3)}
    if variant not in indices:raise ValueError('unknown multiframe condition')
    return [case['images'][i] for i in indices[variant]]


def prepare(folder: Path, output: Path) -> dict:
    """원본 hash·전체 프레임 시각을 검사하고 새 PNG/빈 정답 검토 자료를 생성한다."""
    import cv2
    folder=local_path(folder);output=local_path(output)
    source=folder/'session.json';session=json.loads(source.read_text(encoding='utf-8-sig'))
    for name,key in [('recording.avi','video_sha256'),('video_timestamps.jsonl','timestamps_sha256')]:
        if sha256(folder/name)!=session.get(key):raise ValueError('source hash mismatch: '+name)
    stamps=[json.loads(line) for line in (folder/'video_timestamps.jsonl').read_text().splitlines()]
    if any(f['index']!=i or not math.isfinite(f['timestamp']) or f['timestamp']<0 or
           (i and f['timestamp']<=stamps[i-1]['timestamp']) for i,f in enumerate(stamps)):
        raise ValueError('invalid timestamp/index sequence')
    cap=cv2.VideoCapture(str(folder/'recording.avi'))
    if not cap.isOpened():raise ValueError('source video cannot open')
    count=int(cap.get(cv2.CAP_PROP_FRAME_COUNT));fps=cap.get(cv2.CAP_PROP_FPS)
    if count!=len(stamps):cap.release();raise ValueError('video / timestamp frame count mismatch')
    cases=[];excluded=[];cues=session['cues'];plan=session['plan']
    for i,step in enumerate(plan):
        if step['ab_phase']!='target':continue
        if i>=len(cues) or not cues[i].get('completed'):
            excluded.append(dict(trial=step['ab_trial'],reason='incomplete_or_unrecorded'));continue
        picked=select_frames(stamps,start=cues[i-1]['cue_start'],end=cues[i]['cue_end'])
        if picked is None:
            excluded.append(dict(trial=step['ab_trial'],reason='missing_valid_T_or_history'));continue
        cases.append(dict(case_id=session['session_id']+':'+step['ab_trial']+':T25',trial=step['ab_trial'],
            participant_id=session['participant_id'],baseline_start=cues[i-1]['cue_start'],
            target_start=cues[i]['cue_start'],target_end=cues[i]['cue_end'],images=deepcopy(picked),
            truth={},reviewed=False,transition_truth_by_window={'B-10':None,'B-20':None},
            acquisition_notes=dict(baseline_instruction=plan[i-1]['instruction'],target_instruction=step['instruction'],
                performed_target_confirmed=None,not_model_input=True)))
    output.mkdir(parents=True,exist_ok=False);(output/'frames').mkdir()
    needed={f['index'] for c in cases for f in c['images']};extracted={}
    decoded=0
    try:
        while True:
            ok,bgr=cap.read()
            if not ok:break
            if decoded in needed:
                path=output/'frames'/f'frame_{decoded:08d}.png'
                if not cv2.imwrite(str(path),bgr):raise OSError('PNG save failed')
                extracted[decoded]=dict(_path=str(path),sha256=sha256(path),width=bgr.shape[1],height=bgr.shape[0])
            decoded+=1
    finally:cap.release()
    if decoded!=count or set(extracted)!=needed:raise ValueError('video decode incomplete')
    for case in cases:
        for frame in case['images']:frame.update(extracted[frame['index']])
        case['frame']=case['images'][-1]
    doc=dict(schema_version='multiframe-1',source_session=str(source),session_sha256=sha256(source),
        video_sha256=session['video_sha256'],timestamps_sha256=session['timestamps_sha256'],
        video_frame_count=count,decoded_frame_count=decoded,nominal_video_fps=fps,
        timestamp_source=session.get('timestamp_source'),offset_s=25,tolerance_s=.25,
        conditions={'A':[0],'B-10':[-10,-5,0],'B-20':[-20,-10,0]},
        labels_blind_to_predictions=True,label_status='unreviewed_new_endpoints',cases=cases,excluded=excluded,
        speech_alignment_limit='Cue display/request times are relative. Speech completion uses absolute monotonic clock; recording origin was not saved. Acoustic end cannot be reconstructed exactly.')
    write_json(output/'dataset.json',doc)
    write_review_packet(doc,output)
    return doc


def write_review_packet(doc: dict, output: Path) -> None:
    """참가자용 자료는 모델 결과·기존 정답·시나리오 지시와 분리한다."""
    cases=doc['cases'];folder=Path(doc['source_session']).parent
    review=dict(schema_version='multiframe-review-1',dataset_sha256=sha256(output/'dataset.json'),
        exposure_to_model_outputs=None,cases=[dict(review_id=f'{i:02d}',images=deepcopy(c['images']),
            activity_state=None,intent=None,decision=None,decision_uncertain=None,
            transition_by_window={'B-10':None,'B-20':None},reviewer=None,reviewed=False,
            exclusion_reason=None,performed_action_notes=None) for i,c in enumerate(cases,1)])
    write_json(output/'review_template.json',review)
    write_json(output/'review_key_private.json',{f'{i:02d}':c['case_id'] for i,c in enumerate(cases,1)})
    lines=['# 새 T 참가자 검토 자료 — 모델 출력 없음','',
        '기존 정답은 복사하지 않았습니다. 영상 근거·실제 의도·질문 수용성은 별도로 검토하세요.',
        '각 시행 시작+25초에 가까운 T를 고정했습니다. B-10은 아래 2·3·4번, B-20은 1·2·4번 이미지입니다.',
        '전환은 각 창의 최초와 마지막 상태를 비교해 두 창에 따로 기록하세요. UNKNOWN은 확인 불가입니다.',
        'review_template.json에 새 T 활동/의도/수용성과 두 창의 전환을 별도로 기록합니다. 기존 답은 비워 두었습니다.',
        '모델 결과를 이미 본 경우 exposure_to_model_outputs에 기록합니다. 그러면 맹검 평가로 부르지 않습니다.',
        '본인 기억이 불명확하면 UNCERTAIN/미평가로 남기세요. 안내 수행 여부와 제외 이유도 기록합니다.',
        f'원본: [recording.avi]({(folder/"recording.avi").as_posix()}) — AVI 플레이어 초와 수집 시각은 다릅니다.',
        '아래 원본 frame index로 대응합니다. 이 페이지에는 모델 예측·이전 정답·시나리오 이름을 표시하지 않습니다.','']
    for n,case in enumerate(cases,1):
        lines.extend([f'## 사례 {n:02d}',
                      f'시행 시작 {case["baseline_start"]:.3f}s / 안내 전환 {case["target_start"]:.3f}s',''])
        for frame in case['images']:
            lines.extend([f'수집 {frame["timestamp"]:.3f}s (T{frame["timestamp"]-case["frame"]["timestamp"]:+.3f}s), 원본 index {frame["index"]}',
                          f'![원본 프레임]({Path(frame["_path"]).as_posix()})',''])
        lines.extend(['새 정답: 활동 __ / 실제 의도 __ / 질문 수용성 __ / B-10 전환 __ / B-20 전환 __ / 수행·제외 사유 __',''])
    (output/'REVIEW.md').write_text('\n'.join(lines),encoding='utf-8')


def load_multiframe(path: Path) -> dict:
    path=local_path(path);doc=json.loads(path.read_text(encoding='utf-8-sig'))
    if doc.get('schema_version')!='multiframe-1' or not doc.get('cases'):raise ValueError('nonempty multiframe dataset required')
    source=local_path(doc['source_session'])
    for p,digest in [(source,doc['session_sha256']),(source.parent/'recording.avi',doc['video_sha256']),
                     (source.parent/'video_timestamps.jsonl',doc['timestamps_sha256'])]:
        if sha256(p)!=digest:raise ValueError('source changed')
    stamps=[json.loads(s) for s in (source.parent/'video_timestamps.jsonl').read_text().splitlines()]
    ids=set()
    for case in doc['cases']:
        if case['case_id'] in ids:raise ValueError('duplicate case')
        ids.add(case['case_id'])
        images=case['images']
        expected=select_frames(stamps,start=case['baseline_start'],end=case['target_end'])
        if expected is None or [f['index'] for f in expected]!=[f['index'] for f in images]:raise ValueError('selection changed')
        if case['frame']!=images[-1]:raise ValueError('current image mismatch')
        for f,e in zip(images,expected):
            if f['timestamp']!=e['timestamp'] or not e.get('capture_valid',True):raise ValueError('source timestamp mismatch')
            if sha256(local_path(f['_path']))!=f['sha256']:raise ValueError('image hash mismatch')
    return doc


class MultiFrameBackend(ABBackend):
    def infer_images(self, frames: list[dict]) -> dict:
        import torch
        from PIL import Image
        if len(frames) not in (1,3) or any(not math.isfinite(f['timestamp']) for f in frames) or any(
                a['timestamp']>=b['timestamp'] for a,b in zip(frames,frames[1:])):
            raise ValueError('one or three chronological images required')
        if self.device=='cuda':torch.cuda.synchronize()
        started=time.perf_counter();images=[]
        result=dict(raw='',error=None,input_tokens=0,output_tokens=0,peak_allocated_mb=0.,peak_reserved_mb=0.)
        try:
            if self.device=='cuda':
                result.update(allocated_before_mb=torch.cuda.memory_allocated()/1024**2,reserved_before_mb=torch.cuda.memory_reserved()/1024**2)
                torch.cuda.reset_peak_memory_stats()
            content=[];current=frames[-1]['timestamp']
            for frame in frames:
                with Image.open(frame['_path']) as source:images.append(source.convert('RGB'))
                content.extend([dict(type='text',text=f'capture_time={frame["timestamp"]:.3f}s; relative_to_T={frame["timestamp"]-current:+.3f}s'),dict(type='image')])
            content.append(dict(type='text',text=f'Decide for the LAST image at T={current:.3f}s.'))
            messages=[dict(role='system',content=PROMPT),dict(role='user',content=content)]
            text=self.processor.apply_chat_template(messages,tokenize=False,add_generation_prompt=True)
            result.update(prompt_sha256=hashlib.sha256(text.encode()).hexdigest(),messages=messages)
            inputs=self.processor(text=[text],images=images,return_tensors='pt').to(self.device)
            result.update(input_tokens=inputs['input_ids'].shape[-1],image_sizes=[list(im.size) for im in images],
                          image_grid_thw=inputs['image_grid_thw'].tolist())
            with torch.inference_mode():
                output=self.model.generate(**inputs,do_sample=False,max_new_tokens=self.max_new_tokens,repetition_penalty=1.1)
            generated=output[0,inputs['input_ids'].shape[-1]:]
            result.update(raw=self.processor.decode(generated,skip_special_tokens=True),output_tokens=len(generated),
                          hit_token_limit=len(generated)>=self.max_new_tokens)
        except (RuntimeError,ValueError,OSError) as error:
            result['error']=type(error).__name__+': '+str(error)[:500]
        finally:
            for image in images:image.close()
            if self.device=='cuda':
                torch.cuda.synchronize()
                result.update(peak_allocated_mb=torch.cuda.max_memory_allocated()/1024**2,peak_reserved_mb=torch.cuda.max_memory_reserved()/1024**2)
                result['allocated_peak_increase_mb']=result['peak_allocated_mb']-result['allocated_before_mb']
            result['latency_s']=time.perf_counter()-started
        return result


def run_cases(cases: list[dict], backend: ABBackend, *, warmup: bool = True, journal=None) -> tuple[list[dict],list[dict]]:
    rows=[];calls=[]
    def invoke(case: dict, variant: str, warming: bool = False) -> dict:
        images=condition_frames(case,variant)
        output=backend.infer_images(images)
        parsed,error=parse_output(output['raw']);error=output.get('error') or error
        call=dict(output,parsed=None if error else parsed,error=error,case_id=case['case_id'],variant=variant,
            kind='decision',warmup=warming,input_images=deepcopy(images))
        calls.append(call)
        if journal:journal(dict(record_type='call',**call))
        return call
    if warmup:
        for v in CONDITIONS:invoke(cases[0],v,True)
    for i,case in enumerate(cases):
        order=CONDITIONS[i%3:]+CONDITIONS[:i%3]
        for variant in order:
            call=invoke(case,variant);frame=case['images'][-1]
            row=dict(case_id=case['case_id'],trial=case['trial'],participant_id=case['participant_id'],variant=variant,
                timestamp=frame['timestamp'],image_sha256=frame['sha256'],input_images=call['input_images'],
                truth={},prediction=call['parsed'],raw=call['raw'],error=call['error'],real_model=backend.metadata['real_model'],
                history=[],history_generation_s=0,history_new_calls=0,history_input_tokens=0,history_output_tokens=0,
                **{k:call[k] for k in ('latency_s','input_tokens','output_tokens','peak_allocated_mb','peak_reserved_mb')})
            rows.append(row)
            if journal:journal(dict(record_type='prediction',**row))
            p=row['prediction'] or {}
            print(f'{i+1}/{len(cases)} {variant} {case["case_id"]} {p.get("activity_state")} {p.get("decision")} {call["latency_s"]:.2f}s error={call["error"]}',flush=True)
    return rows,calls


def summarize_multiframe(rows: list[dict]) -> dict:
    result=summarize(rows);result.pop('paired',None)
    for variant in CONDITIONS:
        if variant not in result:continue
        m=result[variant];a=m['activity']['confusion'];d=m['decision']['confusion']
        m['rest_precision']=ratio(a['REST']['REST'],sum(a[c]['REST'] for c in a))
        m['rest_recall']=ratio(a['REST']['REST'],sum(a['REST'].values()))
        m['false_ask_count']=d['WAIT']['ASK_PERMISSION'] if m['decision']['n'] else None
        if not m['activity']['n']:m['activity']['confusion']=None
        if not m['decision']['n']:m['decision']['confusion']=None
        if not m['transition']['n']:m['transition']['confusion']=None
    return result


def main() -> None:
    configure_local_caches()
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    prep=sub.add_parser('prepare');prep.add_argument('session');prep.add_argument('--output',required=True)
    run=sub.add_parser('run');run.add_argument('dataset');run.add_argument('--output',required=True)
    args=parser.parse_args();output=local_path(args.output)
    if args.command=='prepare':
        doc=prepare(local_path(args.session),output);print(f'Prepared {len(doc["cases"])} cases: {output}');return
    dataset=local_path(args.dataset);doc=load_multiframe(dataset)
    cases=[c for c in doc['cases'] if not c.get('excluded')]
    output.mkdir(parents=True,exist_ok=False)
    backend=MultiFrameBackend()
    meta=dict(backend.metadata,dataset=doc,dataset_sha256=sha256(dataset),label_status='unreviewed_new_endpoints',
        study_role='exploratory_development_unlabeled',prompts={'decision':PROMPT},
        decision_prompt_sha256=hashlib.sha256(PROMPT.encode()).hexdigest(),conditions=list(CONDITIONS),
        system_cost='one direct multi-image generation; no observation generation',condition_order='cyclic by case index',
        warmups_per_condition=1,created_at=datetime.now(timezone.utc).isoformat(),
        code_sha256={str(p.relative_to(ROOT)):sha256(p) for p in [*(ROOT/'vlm_ab').glob('*.py'),ROOT/'backend.py',ROOT/'data.py']})
    write_json(output/'started.json',meta)
    for relative,digest in meta['code_sha256'].items():
        target=output/'source_snapshot'/relative;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/relative,target)
        if sha256(target)!=digest:raise RuntimeError('source changed during snapshot')
    with (output/'journal.jsonl').open('x',encoding='utf-8') as stream:
        def journal(item: dict) -> None:
            stream.write(json.dumps(item,ensure_ascii=False,allow_nan=False)+'\n');stream.flush()
        rows,calls=run_cases(cases,backend,journal=journal)
    write_results(output,rows,calls,meta)
    write_json(output/'metrics.json',summarize_multiframe(rows))
    write_json(output/'metadata.json',dict(meta,finished_at=datetime.now(timezone.utc).isoformat(),actual_call_count=len(calls)))
    print(str(output/'metrics.json'),flush=True)


if __name__=='__main__':main()
