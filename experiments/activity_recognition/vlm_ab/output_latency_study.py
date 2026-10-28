"""4B NF4 출력 계약 A/B/C 반복 연구 및 단일 manifest 실행. 기존 앱은 변경하지 않는다."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import shutil

from ..backend import ROOT,configure_local_caches
from ..data import sha256
from .artifacts import write_json
from .data import local_path
from .multiframe import load_multiframe,condition_frames
from .output_latency import prompts,schedule,summarize,contract_flags
from .output_latency_backend import LatencyBackend
from .root_cause_predict import load_frames
from .root_cause_study import REAL_DATA

PREVIOUS=ROOT/'runs/root_cause_20261027'


def load_cases() -> tuple[list[dict],dict]:
    meta=json.loads((PREVIOUS/'4b_timeline_real/metadata.json').read_text(encoding='utf-8'))
    if sha256(REAL_DATA)!=meta['real_dataset_sha256']:raise ValueError('original dataset changed')
    dataset=load_multiframe(REAL_DATA)
    by_id={c['case_id']:c for c in dataset['cases']}
    old={r['case_id']:r for r in map(json.loads,(PREVIOUS/'4b_timeline_real/predictions.jsonl').read_text(encoding='utf-8').splitlines())
         if r['domain']=='D3_real_unlabeled'}
    cases=[]
    for key in meta['real_cases']:
        frames=condition_frames(by_id[key],'B-10')
        actual=[dict(path=f['_path'],timestamp=f['timestamp'],sha256=f['sha256']) for f in frames]
        if actual!=old[key]['input_images']:raise ValueError('original paired images changed')
        cases.append(dict(case_id=key,frames=frames,previous_prediction=old[key]['prediction'],previous_raw=old[key]['raw']))
    return cases,meta


def record(stream, row: dict) -> None:
    stream.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n');stream.flush()


def run(args: argparse.Namespace) -> None:
    configure_local_caches()
    output=local_path(args.output);output.mkdir(parents=True,exist_ok=False)
    if args.manifest:
        if not args.format:raise ValueError('--format is required with --manifest')
        frames=load_frames(local_path(args.manifest))
        backend=LatencyBackend()
        result=backend.measure(frames,args.format)
        result['contract_flags']=contract_flags(result)
        write_json(output/'result.json',dict(result,metadata=backend.metadata,status='experimental_offline_only',
            manifest_sha256=sha256(local_path(args.manifest)),created_at=datetime.now(timezone.utc).isoformat()))
        print(json.dumps({k:result[k] for k in ('prediction','error','total_s','output_tokens','phase_s')},ensure_ascii=False,indent=2))
        if result['error'] or result['contract_flags']:raise SystemExit(2)
        return
    cases,previous=load_cases();by_id={c['case_id']:c for c in cases}
    ordered=schedule([c['case_id'] for c in cases],args.repeats)
    sources=[*(ROOT/'vlm_ab').glob('*.py'),ROOT/'backend.py',ROOT/'data.py']
    meta=dict(created_at=datetime.now(timezone.utc).isoformat(),repeats=args.repeats,planned_schedule=ordered,
        prompts=prompts(),source_hashes={str(p.relative_to(ROOT)):sha256(p) for p in sources},
        cases=cases,previous_metadata_sha256=sha256(PREVIOUS/'4b_timeline_real/metadata.json'),
        previous_predictions_sha256=sha256(PREVIOUS/'4b_timeline_real/predictions.jsonl'),
        dataset_sha256=sha256(REAL_DATA),participant_ground_truth=None,
        timing_notes='Wall clock with CUDA sync at transfer, first generated callback, generation end, request end. Processor includes image processing and text tokenization. TTFT is not pure prefill. Model load and warmup excluded; diagnostic token counting and log serialization excluded.')
    for name,digest in meta['source_hashes'].items():
        target=output/'source_snapshot'/name;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/name,target)
        if sha256(target)!=digest:raise RuntimeError('source changed during snapshot')
    write_json(output/'plan.json',meta)
    backend=LatencyBackend();meta['model']=backend.metadata
    for field in ('model','quantization','revision','local_model_files','seed','do_sample','repetition_penalty',
                  'min_pixels','max_pixels','attention','compute_dtype'):
        if backend.metadata[field]!=previous[field]:raise ValueError('original model setting differs: '+field)
    write_json(output/'started.json',meta)
    rows=[]
    with (output/'calls.jsonl').open('x',encoding='utf-8') as journal:
        for name in 'ABC':
            result=backend.measure(cases[0]['frames'],name)
            record(journal,dict(result,kind='warmup',case_id=cases[0]['case_id']))
            print('warmup',name,result['total_s'],result['error'],flush=True)
        for index,item in enumerate(ordered):
            result=backend.measure(by_id[item['case_id']]['frames'],item['format'])
            row=dict(result,**{k:v for k,v in item.items() if k!='format'},kind='measurement')
            rows.append(row);record(journal,row)
            p=row['prediction'] or {}
            print(index+1,item['format'],item['repeat'],item['case_id'],p.get('decision'),row['output_tokens'],
                  round(row['total_s'],3),row['error'],flush=True)
            if 'OutOfMemory' in (row['error'] or ''):raise RuntimeError('OOM: stop before further GPU calls')
        # Paired diagnostic controls: same instrumentation except first-token callback.
        controls=[next(c for c in cases if ':r02_rest:' in c['case_id']),cases[0]]
        for i,case in enumerate(controls):
            for name in 'ABC':
                for probe in ([True,False] if i==0 else [False,True]):
                    result=backend.measure(case['frames'],name,probe_first=probe)
                    record(journal,dict(result,kind='instrumentation_control',case_id=case['case_id']))
                    print('control',name,probe,round(result['total_s'],3),flush=True)
    write_json(output/'summary.json',summarize(rows))
    write_json(output/'metadata.json',dict(meta,finished_at=datetime.now(timezone.utc).isoformat(),
                                         measured_calls=len(rows),warmup_calls=3,control_calls=12))


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True)
    parser.add_argument('--repeats',type=int,default=3)
    parser.add_argument('--manifest',help='single inference, no warmup; use the existing B-10 manifest format')
    parser.add_argument('--format',choices=('A','B','C'))
    args=parser.parse_args()
    if args.repeats<1:parser.error('repeats must be positive')
    run(args)


if __name__=='__main__':main()
