"""별도 프로세스에서 로컬 4B NF4 하나를 로드해 단일 호출 의도 추론만 실행한다."""
import base64
from contextlib import nullcontext, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile

from experiments.activity_recognition.data import sha256
from experiments.activity_recognition.vlm_ab.data import local_path
from experiments.activity_recognition.vlm_ab.root_cause_backend import DiagnosticBackend,image_content
from .intent_protocol import SCORE_POLICIES
from .visual_intent import VisualIntentEstimator

ROOT=Path(__file__).resolve().parents[1]


def emit(value: dict) -> None:
    print(json.dumps(value,ensure_ascii=False,allow_nan=False),flush=True)


def request_frames(items: list[dict],directory: Path | None = None) -> list[dict]:
    if not isinstance(items,list) or len(items)!=3:raise ValueError('three_frames')
    frames=[]
    for i,item in enumerate(items):
        if set(item)=={'timestamp','png'}:
            data=base64.b64decode(item['png'],validate=True)
            if not data.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError('png_required')
            if directory is None:
                source=io.BytesIO(data)
            else:
                path=directory/f'{i}.png';path.write_bytes(data)
                source=str(path)
            frames.append(dict(_path=source,timestamp=item['timestamp'],sha256=hashlib.sha256(data).hexdigest()))
        elif set(item)=={'timestamp','_path','sha256'}:
            path=local_path(item['_path'])
            if sha256(path)!=item['sha256']:raise ValueError('image_hash')
            frames.append(dict(item,_path=str(path)))
        else:raise ValueError('frame_contract')
    image_content(frames)
    return frames


def main() -> None:
    try:
        options=json.loads(sys.argv[1]) if len(sys.argv)>1 else dict(max_pixels=262144,max_new_tokens=640)
        with redirect_stdout(sys.stderr):backend=DiagnosticBackend('4b','nf4',max_pixels=options['max_pixels'])
        estimator=VisualIntentEstimator(backend,max_new_tokens=options['max_new_tokens'],
                                        decision_policy=options.get('decision_policy','rest_only'))
        backend.metadata['max_new_tokens']=options['max_new_tokens']
        backend.metadata['decision_policy']=estimator.decision_policy
        emit(dict(type='ready',metadata=backend.metadata))
    except Exception as error:
        emit(dict(type='fatal',error=type(error).__name__));return
    temporary=ROOT/'proactive_v1/runtime/visual-intent';temporary.mkdir(parents=True,exist_ok=True)
    while True:
        line=sys.stdin.readline(8*1024*1024+1)
        if not line:return
        request={}
        try:
            if len(line.encode('utf-8'))>8*1024*1024:raise ValueError('protocol_size')
            request=json.loads(line)
            if not isinstance(request,dict):request={};raise ValueError('request_contract')
            if set(request)!={'id','frames'} or not isinstance(request['id'],str):raise ValueError('request_contract')
            storage=(nullcontext() if estimator.decision_policy in SCORE_POLICIES
                     else tempfile.TemporaryDirectory(prefix='frames-',dir=temporary))
            with storage as directory:
                frames=request_frames(request['frames'],Path(directory) if directory else None)
                with redirect_stdout(sys.stderr):result=estimator.estimate(frames)
                result['input_images']=[dict(timestamp=f['timestamp'],sha256=f['sha256']) for f in frames]
                emit(dict(result,type='result',id=request['id']))
        except Exception as error:
            emit(dict(type='result',id=request.get('id'),error=type(error).__name__,raw='',prediction=None))


if __name__=='__main__':main()
