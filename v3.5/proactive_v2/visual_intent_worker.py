"""별도 프로세스에서 로컬 4B NF4 하나를 로드해 단일 호출 의도 추론만 실행한다."""
import base64
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import sys

from .intent_protocol import validate_frames
from .qwen_backend import QwenBackend
from .visual_intent import VisualIntentEstimator

ROOT=Path(__file__).resolve().parents[1]


def emit(value: dict) -> None:
    print(json.dumps(value,ensure_ascii=False,allow_nan=False),flush=True)


def request_frames(items: list[dict]) -> list[dict]:
    if not isinstance(items,list) or len(items)!=3:raise ValueError('three_frames')
    frames=[]
    for item in items:
        if set(item)=={'timestamp','png'}:
            data=base64.b64decode(item['png'],validate=True)
            if not data.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError('png_required')
            frames.append(dict(_path=io.BytesIO(data),timestamp=item['timestamp'],sha256=hashlib.sha256(data).hexdigest()))
        elif set(item)=={'timestamp','_path','sha256'}:
            path=Path(item['_path']).resolve()
            if not path.is_relative_to(ROOT / 'experiments' / 'activity_recognition'):
                raise ValueError('invalid image path')
            with path.open('rb') as image:
                if hashlib.file_digest(image, 'sha256').hexdigest()!=item['sha256']:raise ValueError('image_hash')
            frames.append(dict(item,_path=str(path)))
        else:raise ValueError('frame_contract')
    validate_frames(frames)
    return frames


def main() -> None:
    try:
        options=json.loads(sys.argv[1]) if len(sys.argv)>1 else dict(max_pixels=262144,max_new_tokens=640)
        with redirect_stdout(sys.stderr):backend=QwenBackend(max_pixels=options['max_pixels'])
        estimator=VisualIntentEstimator(backend,max_new_tokens=options['max_new_tokens'],
                                        decision_policy=options.get('decision_policy','score_v3_5'))
        backend.metadata['max_new_tokens']=options['max_new_tokens']
        backend.metadata['decision_policy']=estimator.decision_policy
        emit(dict(type='ready',metadata=backend.metadata))
    except Exception as error:
        print(f'Qwen worker startup failed: {error}', file=sys.stderr, flush=True)
        emit(dict(type='fatal',error=type(error).__name__));return
    while True:
        line=sys.stdin.readline(8*1024*1024+1)
        if not line:return
        request={}
        try:
            if len(line.encode('utf-8'))>8*1024*1024:raise ValueError('protocol_size')
            request=json.loads(line)
            if not isinstance(request,dict):request={};raise ValueError('request_contract')
            if set(request)!={'id','frames'} or not isinstance(request['id'],str):raise ValueError('request_contract')
            frames=request_frames(request['frames'])
            with redirect_stdout(sys.stderr):result=estimator.estimate(frames)
            result['input_images']=[dict(timestamp=f['timestamp'],sha256=f['sha256']) for f in frames]
            emit(dict(result,type='result',id=request['id']))
        except Exception as error:
            emit(dict(type='result',id=request.get('id'),error=type(error).__name__,raw='',prediction=None))


if __name__=='__main__':main()
