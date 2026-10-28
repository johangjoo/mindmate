"""검증 후보의 실제 이미지 추론 CLI. 외부 발화/앱 설정 변경 없이 원문을 저장한다."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path

from ..data import sha256
from .artifacts import write_json
from .data import local_path
from .root_cause import fact_input,parse_compact,parse_decision,decision_prompt,observation_prompt,evaluation_view
from .root_cause_backend import DiagnosticBackend,image_content
from .root_cause_study import pipeline_row


def predict(backend: DiagnosticBackend, frames: list[dict], *, mode: str = 'direct', contract: str = 'timeline') -> dict:
    """VLM 원문을 그대로 반환한다. 실패/논리 표식으로 ASK/WAIT를 생성하지 않는다."""
    if mode not in ('direct','two-stage'):raise ValueError('unsupported mode')
    image_content(frames)
    times=['T'] if len(frames)==1 else ['T-10','T-5','T']
    prompt=decision_prompt(contract,times)
    calls=[];observation=None
    if mode=='two-stage':
        observation=backend.infer(observation_prompt(times),frames=frames,max_new_tokens=256)
        parsed,error=parse_compact(observation['raw'],times=times,observation=True)
        observation=dict(observation,prediction=None if observation.get('error') or error else parsed,
            error=observation.get('error') or error)
        calls.append(dict(observation,stage='observation'))
        if observation['error']:
            result=pipeline_row(dict(raw='',prediction=None,error='upstream_observation_invalid',latency_s=0.),{},observation)
            return dict(result,calls=calls,mode=mode,contract=contract,logical_flags=[])
        response=backend.infer(prompt,text_input=fact_input(parsed['observations']))
    else:
        response=backend.infer(prompt,frames=frames)
    parsed,error=parse_decision(response['raw'],contract,times)
    response=dict(response,prediction=None if response.get('error') or error else parsed,error=response.get('error') or error)
    calls.append(dict(response,stage='decision'))
    flags=[]
    if response['prediction']:
        view=evaluation_view(parsed)
        state=view['activity_state'];transition=view['activity_transition']
        if (state,transition) in [('WORK','WORK_TO_REST'),('REST','REST_TO_WORK')]:flags.append('state_transition_conflict')
        if state in ('WORK','UNKNOWN') and parsed['decision']=='ASK_PERMISSION':flags.append('review_activity_ask_consistency')
        if len(frames)==1 and transition!='UNKNOWN':flags.append('transition_without_history')
    return dict(pipeline_row(response,{},observation),calls=calls,mode=mode,contract=contract,logical_flags=flags)


def load_frames(path: Path) -> list[dict]:
    doc=json.loads(local_path(path).read_text(encoding='utf-8-sig'))
    if set(doc)!={'frames'} or not isinstance(doc['frames'],list):raise ValueError('manifest must contain frames only')
    frames=[]
    for source in doc['frames']:
        if set(source)!={'_path','timestamp','sha256'}:raise ValueError('exact _path/timestamp/sha256 fields required')
        image=local_path(source['_path'])
        if sha256(image)!=source['sha256']:raise ValueError('image hash mismatch')
        frames.append(dict(source,_path=str(image)))
    image_content(frames)
    return frames


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest')
    parser.add_argument('--model',choices=('2b','4b'),required=True)
    parser.add_argument('--quantization',choices=('fp16','nf4'),required=True)
    parser.add_argument('--mode',choices=('direct','two-stage'),default='direct')
    parser.add_argument('--contract',choices=('baseline','focused','timeline'),default='timeline')
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    manifest=local_path(args.manifest);frames=load_frames(manifest)
    output=local_path(args.output);output.mkdir(parents=True,exist_ok=False)
    backend=DiagnosticBackend(args.model,args.quantization)
    result=predict(backend,frames,mode=args.mode,contract=args.contract)
    prompt=decision_prompt(args.contract,['T'] if len(frames)==1 else ['T-10','T-5','T'])
    write_json(output/'result.json',dict(result,input_frames=frames,manifest_sha256=sha256(manifest),
        metadata=backend.metadata,created_at=datetime.now(timezone.utc).isoformat(),
        decision_prompt=prompt,decision_prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
        observation_prompt=observation_prompt(['T'] if len(frames)==1 else ['T-10','T-5','T']) if args.mode=='two-stage' else None,
        deployment_status='experimental_offline_only_not_participant_validated'))
    print(json.dumps({k:result[k] for k in ('prediction','error','latency_s','logical_flags')},ensure_ascii=False,indent=2))
    if result['error']:raise SystemExit(2)


if __name__=='__main__':main()
