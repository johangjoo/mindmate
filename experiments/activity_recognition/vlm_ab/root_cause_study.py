"""D1 합성, D2 관측 분리, D3 직접 영상, 기존 정답 시점 개발 평가를 분리 실행."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import shutil

from ..backend import ROOT,configure_local_caches
from ..data import sha256
from .artifacts import write_json
from .data import load_dataset,local_path
from .multiframe import load_multiframe,condition_frames
from .root_cause import BASELINE,COMPACT,FOCUSED,TIMELINE,OBSERVE,DIAGNOSTIC_TRIALS,fact_input,parse_compact,parse_decision,synthetic_cases,metrics,evaluation_view,decision_prompt
from .root_cause_backend import DiagnosticBackend

REAL_DATA=ROOT/'data/multiframe_T25_20261027/dataset.json'
LABELED_DATA=ROOT/'data/vlm_ab_room_20261027_023801/ab_reviewed_20261026T180931263482Z.json'


def summarize(rows: list[dict]) -> dict:
    return {domain:metrics([r for r in rows if r['domain']==domain]) for domain in sorted({r['domain'] for r in rows})}


def validate_observation_cache(source: dict, current: dict, cached: dict, case_ids: list[str]) -> None:
    for field in ('model','quantization','local_model_files','seed','do_sample','repetition_penalty',
                  'min_pixels','max_pixels','attention','compute_dtype'):
        if field not in source or source[field]!=current[field]:raise ValueError('cached setting mismatch: '+field)
    for case_id in case_ids:
        if case_id not in cached:raise ValueError('missing cached observation: '+case_id)
        row=cached[case_id]
        parsed,error=parse_compact(row['raw'],times=['T-10','T-5','T'],observation=True)
        if row['error']:
            if row['prediction'] is not None:raise ValueError('failed observation was repaired')
        elif error or parsed!=row['prediction']:
            raise ValueError('cached parsed observation differs from raw')


def pipeline_row(result: dict, truth: dict, observation: dict | None = None) -> dict:
    """원문 판단은 보존하며 두 단계 총비용과 최대 메모리만 집계한다."""
    observation=observation or {}
    cost=observation.get('latency_s',0.)
    row=dict(result,truth=truth,observation_generation_s=cost,decision_latency_s=result['latency_s'],
             latency_s=result['latency_s']+cost,observation_error=observation.get('error'))
    for field in ('peak_allocated_mb','peak_reserved_mb'):
        row[field]=max(result.get(field,0.),observation.get(field,0.))
    return row


def run(args: argparse.Namespace) -> None:
    configure_local_caches()
    output=local_path(args.output);output.mkdir(parents=True,exist_ok=False)
    real=load_multiframe(REAL_DATA)
    cases=[c for c in real['cases'] if c['trial'] in DIAGNOSTIC_TRIALS]
    if args.all_real:cases=real['cases']
    if args.synthetic_only:cases=[]
    labeled=load_dataset(LABELED_DATA) if args.labeled else None
    synthetic=[] if args.skip_synthetic else synthetic_cases()
    prompt={'baseline':BASELINE,'compact':COMPACT,'focused':FOCUSED,'timeline':TIMELINE}[args.contract]
    cached={}
    if args.observations:
        source=local_path(args.observations)
        meta=json.loads((source/'metadata.json').read_text(encoding='utf-8'))
        if (meta['model'],meta['quantization'])!=(args.model,args.quantization):raise ValueError('observation model mismatch')
        if meta['prompts']['observation']!=OBSERVE:raise ValueError('observation prompt mismatch')
        for row in map(json.loads,(source/'observations.jsonl').read_text(encoding='utf-8').splitlines()):
            if row['case_id'] in cached:raise ValueError('duplicate observation')
            cached[row['case_id']]=row
    metadata=dict(created_at=datetime.now(timezone.utc).isoformat(),contract=args.contract,
        real_dataset=str(REAL_DATA),real_dataset_sha256=sha256(REAL_DATA),
        labeled_dataset_sha256=sha256(LABELED_DATA) if labeled else None,
        real_cases=[c['case_id'] for c in cases],synthetic_cases=synthetic,
        prompts=dict(decision=prompt,observation=OBSERVE),
        groups='D1 synthetic policy; D2/D3 T25 unlabeled development; labeled_SF original reviewed time development',
        source_hashes={str(p.relative_to(ROOT)):sha256(p) for p in [*(ROOT/'vlm_ab').glob('*.py'),ROOT/'backend.py',ROOT/'data.py']},
        cached_observations=str(args.observations) if args.observations else None)
    if args.observations:
        metadata['cache_hashes']={name:sha256(source/name) for name in ('metadata.json','observations.jsonl')}
    for relative,digest in metadata['source_hashes'].items():
        target=output/'source_snapshot'/relative;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/relative,target)
        if sha256(target)!=digest:raise RuntimeError('source changed during snapshot')
    write_json(output/'plan.json',metadata)
    backend=DiagnosticBackend(args.model,args.quantization)
    metadata.update(backend.metadata)
    if args.observations:validate_observation_cache(meta,backend.metadata,cached,[c['case_id'] for c in cases])
    write_json(output/'started.json',metadata)
    rows=[];observations=[];calls=0
    with (output/'calls.jsonl').open('x',encoding='utf-8') as journal, (output/'predictions.jsonl').open('x',encoding='utf-8') as predictions, (output/'observations.jsonl').open('x',encoding='utf-8') as obsfile:
        def record(stream, item: dict) -> None:
            stream.write(json.dumps(item,ensure_ascii=False,allow_nan=False)+'\n');stream.flush()

        def invoke(case_id: str, domain: str, *, frames=None, text_input=None, observation=False, warmup=False) -> dict:
            nonlocal calls
            times=['T'] if frames and len(frames)==1 else ['T-10','T-5','T']
            result=backend.infer(OBSERVE if observation else decision_prompt(args.contract,times),frames=frames,text_input=text_input,
                max_new_tokens=256 if observation else 640)
            parsed,error=parse_compact(result['raw'],times=times,observation=True) if observation else parse_decision(result['raw'],args.contract,times)
            error=result['error'] or error
            result.update(case_id=case_id,domain=domain,warmup=warmup,contract=args.contract,
                prediction=None if error else parsed,error=error,
                input_images=[dict(timestamp=f['timestamp'],sha256=f['sha256'],path=f['_path']) for f in (frames or [])])
            record(journal,result);calls+=1
            if result['error'] and 'OutOfMemory' in result['error']:raise RuntimeError(result['error'])
            return result

        def prediction(result: dict, truth: dict | None = None, observation: dict | None = None) -> None:
            row=pipeline_row(result,truth or {},observation)
            rows.append(row);record(predictions,row)
            p=evaluation_view(row['prediction'])
            print(f"{len(rows)} {row['domain']} {row['case_id']} {p.get('activity_state')} {p.get('decision')} {row['latency_s']:.2f}s {row['error']}",flush=True)

        if synthetic:invoke('warmup','D1',text_input=fact_input(synthetic[0]['observations']),warmup=True)
        if cases:invoke('warmup','D3',frames=condition_frames(cases[0],'B-10'),warmup=True)
        if cases and not cached and not args.skip_d2:invoke('warmup','observation',frames=condition_frames(cases[0],'B-10'),observation=True,warmup=True)
        for case in synthetic:
            prediction(invoke(case['case_id'],'D1_'+case['domain'],text_input=fact_input(case['observations'],case.get('participant_statement'))),case['truth'])
        for i,case in enumerate(cases):
            frames=condition_frames(case,'B-10')
            def direct() -> None:
                prediction(invoke(case['case_id'],'D3_real_unlabeled',frames=frames))
            if args.skip_d2:
                direct();continue
            if i%2==0:direct()
            obs=cached.get(case['case_id'])
            if obs is not None:
                if obs['input_images']!=[dict(timestamp=f['timestamp'],sha256=f['sha256'],path=f['_path']) for f in frames]:
                    raise ValueError('observation image/time mismatch')
            else:obs=invoke(case['case_id'],'observation',frames=frames,observation=True)
            observations.append(obs);record(obsfile,obs)
            if obs['error']:
                prediction(dict(case_id=case['case_id'],domain='D2_real_unlabeled',prediction=None,raw='',
                    error='upstream_observation_invalid',latency_s=0.,contract=args.contract),observation=obs)
            else:
                prediction(invoke(case['case_id'],'D2_real_unlabeled',text_input=fact_input(obs['prediction']['observations'])),observation=obs)
            if i%2:direct()
        if labeled:
            # 정답 시점만 사용. T25의 라벨로 복사하지 않는다.
            invoke('warmup','labeled_SF',frames=[labeled['cases'][0]['frame']],warmup=True)
            for case in labeled['cases']:
                prediction(invoke(case['case_id'],'labeled_SF_development',frames=[case['frame']]),case['truth'])
    write_json(output/'metrics.json',summarize(rows))
    write_json(output/'metadata.json',dict(metadata,finished_at=datetime.now(timezone.utc).isoformat(),
        actual_calls=calls,prediction_count=len(rows),observation_count=len(observations)))
    print(json.dumps(summarize(rows),ensure_ascii=False,indent=2),flush=True)


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model',choices=('2b','4b'),required=True)
    parser.add_argument('--quantization',choices=('fp16','nf4'),required=True)
    parser.add_argument('--contract',choices=('baseline','compact','focused','timeline'),default='baseline')
    parser.add_argument('--output',required=True)
    parser.add_argument('--observations',help='same-model frozen observation run, exact image/time match required')
    parser.add_argument('--labeled',action='store_true')
    parser.add_argument('--all-real',action='store_true')
    parser.add_argument('--synthetic-only',action='store_true')
    parser.add_argument('--skip-synthetic',action='store_true')
    parser.add_argument('--skip-d2',action='store_true')
    run(parser.parse_args())


if __name__=='__main__':main()
