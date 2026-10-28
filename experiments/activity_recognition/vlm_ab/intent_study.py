"""A Full / B Minimal / C Intent. 참가자 정답 없는 기존10개 개발 비교."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import shutil
import time

from proactive_v1.visual_intent import INTENT_PROMPT,VisualIntentEstimator
from ..backend import ROOT,configure_local_caches
from ..data import sha256
from .artifacts import write_json
from .data import local_path
from .output_latency import prompts as previous_prompts,parse_output,schedule,summarize,distribution
from .output_latency_study import load_cases
from .root_cause import FOCUSED_POLICY
from .root_cause_backend import DiagnosticBackend

PROJECT=ROOT.parents[1]


def prompts() -> dict[str,str]:
    previous=previous_prompts()
    return {'A':previous['A'],'B':previous['C'],'C':INTENT_PROMPT}


def contract_issues(row: dict) -> list[str]:
    issues=[]
    if row.get('hit_token_limit'):issues.append('token_budget_reached')
    if row['format']=='B' and row.get('prediction') and len(row['prediction']['evidence'].split())>12:
        issues.append('length_contract')
    if row['format']=='C' and 'length_contract' in row.get('issues',[]):issues.append('length_contract')
    return issues


def aggregate(rows: list[dict]) -> dict:
    aggregates={}
    for name in sorted({r['format'] for r in rows}):
        group=[r for r in rows if r['format']==name]
        # Older summary's B/C label meanings differ; only reuse its generic distributions.
        aggregates[name]=summarize([dict(r,format='A') for r in group])['A']
        eligible=[r for r in group if not r['error'] and not contract_issues(r)]
        aggregates[name].update(intent_accuracy=None,eligible_count=len(eligible),
            complete_contract_rate=len(eligible)/len(group),eligible_total_s=distribution([r['total_s'] for r in eligible]),
            issues=[dict(case_id=r['case_id'],repeat=r['repeat'],issues=r['issues']) for r in group if r['issues']])
    return aggregates


def run(args: argparse.Namespace) -> None:
    configure_local_caches()
    output=local_path(args.output);output.mkdir(parents=True,exist_ok=False)
    cases,previous=load_cases();by_id={c['case_id']:c for c in cases}
    order=([dict(case_id=c['case_id'],format='C',repeat=0,position=0) for c in cases] if args.pilot
           else schedule([c['case_id'] for c in cases],args.repeats))
    sources=[*(ROOT/'vlm_ab').glob('*.py'),ROOT/'backend.py',ROOT/'data.py',PROJECT/'proactive_v1/visual_intent.py']
    metadata=dict(created_at=datetime.now(timezone.utc).isoformat(),prompts=prompts(),schedule=order,cases=cases,
        labels={'A':'Full Timeline','B':'previous Minimal JSON (old C)','C':'Compact Intent'},pilot=args.pilot,
        source_hashes={str(p.relative_to(PROJECT)):sha256(p) for p in sources},ground_truth=None)
    for relative,digest in metadata['source_hashes'].items():
        target=output/'source_snapshot'/relative;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(PROJECT/relative,target)
        if sha256(target)!=digest:raise RuntimeError('source changed during snapshot')
    write_json(output/'plan.json',metadata)
    backend=DiagnosticBackend('4b','nf4');estimator=VisualIntentEstimator(backend)
    for field in ('revision','quantization','local_model_files','min_pixels','max_pixels','seed','do_sample','repetition_penalty'):
        if backend.metadata[field]!=previous[field]:raise ValueError('baseline setting differs: '+field)
    metadata['model']=backend.metadata
    write_json(output/'started.json',metadata)
    def infer(case,name):
        if name=='C':result=estimator.estimate(case['frames'])
        else:
            result=backend.infer(prompts()[name],frames=case['frames'],max_new_tokens=640)
            start=time.perf_counter();parsed,error=parse_output(result['raw'],'A' if name=='A' else 'C')
            result.update(prediction=None if result['error'] or error else parsed,error=result['error'] or error,
                          parse_s=time.perf_counter()-start,issues=[])
        result.update(format=name,total_s=result['latency_s']+result['parse_s'],phase_s={'inference':result['latency_s'],'parse':result['parse_s']},
            peak_allocated_mib=result['peak_allocated_mb'],peak_reserved_mib=result['peak_reserved_mb'],
            input_images=[dict(path=f['_path'],timestamp=f['timestamp'],sha256=f['sha256']) for f in case['frames']],
            system_tokens=len(backend.processor.tokenizer.encode(prompts()[name],add_special_tokens=False)),
            policy_tokens=len(backend.processor.tokenizer.encode(FOCUSED_POLICY,add_special_tokens=False)))
        return result
    rows=[]
    with (output/'calls.jsonl').open('x',encoding='utf-8') as journal:
        def record(row):journal.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n');journal.flush()
        for name in ('C' if args.pilot else 'ABC'):
            record(dict(infer(cases[0],name),kind='warmup',case_id=cases[0]['case_id']))
        for i,item in enumerate(order):
            row=dict(infer(by_id[item['case_id']],item['format']),kind='measurement',
                     **{k:v for k,v in item.items() if k!='format'})
            record(row);rows.append(row)
            print(i+1,row['format'],row['repeat'],row['case_id'],row.get('prediction'),round(row['total_s'],3),row['error'],row['issues'],flush=True)
            if 'OutOfMemory' in (row['error'] or ''):raise RuntimeError('OOM')
    write_json(output/'summary.json',aggregate(rows))
    write_json(output/'metadata.json',dict(metadata,finished_at=datetime.now(timezone.utc).isoformat()))


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True);parser.add_argument('--pilot',action='store_true')
    parser.add_argument('--repeats',type=int,default=3)
    args=parser.parse_args()
    if args.repeats<1:parser.error('positive repeats required')
    run(args)


if __name__=='__main__':main()
