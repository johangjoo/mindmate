"""Synthetic blank-image transport smoke. Not an activity-accuracy benchmark."""
import argparse
import asyncio
import base64
import io
import json
from pathlib import Path
import time
from proactive.client import VLMClient, request


async def main():
    from PIL import Image
    parser = argparse.ArgumentParser()
    parser.add_argument('--url',default='http://127.0.0.1:8767')
    parser.add_argument('--token-file',default='outputs/vlm/token.txt')
    args = parser.parse_args()
    token = Path(args.token_file).read_text().strip()
    print(json.dumps(request(args.url+'/health',{'Authorization':'Bearer '+token})))
    out = io.BytesIO()
    Image.new('RGB',(320,240),(128,128,128)).save(out,format='JPEG')
    now = time.time()
    frames = [dict(timestamp=now+offset,jpeg=base64.b64encode(out.getvalue()).decode()) for offset in (-10,-5,0)]
    result = await VLMClient(args.url,token).infer(frames)
    print(json.dumps(result))
    if result['allowed']:
        raise RuntimeError('blank scene must not permit a reminder')


if __name__ == '__main__':
    asyncio.run(main())
