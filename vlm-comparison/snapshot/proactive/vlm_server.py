"""PC-only token protected Qwen3-VL endpoint; no camera, microphone or DB access."""
import argparse
import asyncio
import base64
import io
import json
import logging
import os
import secrets
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from proactive.intent_protocol import MAX_REQUEST_BYTES, validate_frames
from proactive.ysi_intent import FOCUS_INTENT_PROMPT, parse_intent

MODEL_REVISION = 'ebb281ec70b05090aa6165b016eac8ec08e71b17'


class QwenBackend:
    def __init__(self, path):
        self.path = path
        self.model = self.processor = None

    def load(self):
        if self.model is not None:
            return
        import torch
        from transformers import AutoProcessor, BitsAndBytesConfig, Qwen3VLForConditionalGeneration
        if not torch.cuda.is_available():
            raise RuntimeError('CUDA required')
        processor = AutoProcessor.from_pretrained(self.path, local_files_only=True,
                                                  min_pixels=4096, max_pixels=262144)
        model = Qwen3VLForConditionalGeneration.from_pretrained(
            self.path, local_files_only=True, device_map={'': 0}, dtype=torch.float16,
            attn_implementation='sdpa', quantization_config=BitsAndBytesConfig(
                load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=torch.float16)).eval()
        self.processor, self.model = processor, model

    def infer(self, frames):
        import torch
        self.load()
        # Preserve YSI focus policy, add observable person count for the host gate.
        prompt = FOCUS_INTENT_PROMPT.replace('exactly six fields','exactly eight fields').replace(
            '"reason":"visible attention evidence"}', '"reason":"visible attention evidence","person_count":1}')
        # Keep the original decision policy/enums; describe observations for the Korean UI
        # in this same inference, without a second translation or activity-classifier call.
        prompt = prompt.replace(
            'Use English. past and now: 2-4 words each. reason: 3-6 words. Keep observations separate from hypotheses.',
            '''Write past, now and reason in concise Korean; keep JSON keys and enum values unchanged.
past: one short clause about earlier visible behavior. now: one short clause describing the specific
current activity/posture and visible object, phrased tentatively ("...하는 것으로 보임").
Describe what is actually visible, such as lying down, reading a book, writing on paper, using a keyboard,
looking at a phone, or resting. These are examples, not a forced list; use other visible activities as needed.
Distinguish book reading, writing and phone use instead of merely saying focused/casual or allowed/blocked.
Do not infer studying from sitting at a desk alone. Do not infer sleeping from lying down or stillness alone.
Only with visible closed eyes and a resting posture across images may sleep be suggested, explicitly as
uncertain; otherwise describe the posture/eyes that can be seen. Do not invent obscured objects or actions.
If no activity can be established, say "현재 행동을 판단하기 어려움" and describe the limitation in reason.
reason: one short Korean clause stating the actual visible cue supporting attention/decision.
Keep each of past, now and reason within 8 Korean space-separated words. Keep observations separate from hypotheses.''')
        prompt += '\nperson_count is an integer count of visible people in image T. If count is not exactly one choose WAIT. Use 0 if no person can be established.'
        content = []
        for index, frame in enumerate(frames):
            content.extend([dict(type='text',text=f'{("T-10","T-5","T")[index]}: capture_time={frame["timestamp"]:.3f}s'),
                            dict(type='image')])
        text = self.processor.apply_chat_template([
            dict(role='system',content=prompt), dict(role='user',content=content)],
            tokenize=False,add_generation_prompt=True)
        inputs = self.processor(text=[text],images=[f['image'] for f in frames],return_tensors='pt').to('cuda')
        with torch.inference_mode():
            output = self.model.generate(**inputs,do_sample=False,max_new_tokens=192,repetition_penalty=1.1)
        generated = output[0,inputs['input_ids'].shape[-1]:]
        raw = self.processor.decode(generated,skip_special_tokens=True)
        from proactive.intent_protocol import unique_pairs
        data = json.loads(raw,object_pairs_hook=unique_pairs)
        count = data.pop('person_count')
        if type(count) is not int or not 0 <= count <= 100:
            raise ValueError('invalid person count')
        parsed = parse_intent(json.dumps(data))
        if parsed.error or parsed.attention is None or len(generated) >= 192:
            raise ValueError('invalid model result')
        return dict(parsed.prediction(),person_count=count)


def create_app(token, backend, *, benchmark_runner=None):
    if len(token) < 24:
        raise ValueError('VLM token must contain at least 24 characters')
    app = FastAPI(title='MindMate VLM', docs_url=None, redoc_url=None)
    lock = asyncio.Lock()

    def auth(request):
        if not secrets.compare_digest(request.headers.get('authorization',''), 'Bearer '+token):
            raise HTTPException(401,'invalid token')

    @app.get('/health')
    async def health(request: Request):
        auth(request)
        return dict(status='ready' if getattr(backend,'model',None) is not None else 'not_loaded', busy=lock.locked())

    @app.post('/v1/intent')
    async def intent(request: Request):
        auth(request)
        if lock.locked():
            raise HTTPException(503,'busy')
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > MAX_REQUEST_BYTES:
                raise HTTPException(413,'request too large')
        images = []
        try:
            payload = json.loads(data)
            request_id = payload['request_id']
            if not isinstance(request_id,str) or not 1 <= len(request_id) <= 80:
                raise ValueError('request id')
            frames = payload['frames']
            validate_frames(frames)
            # Transport contract uses wall-clock capture times; reject replay/future observations.
            if not -2 <= time.time()-frames[-1]['timestamp'] <= 20:
                raise ValueError('stale capture')
            from PIL import Image
            for frame in frames:
                raw = base64.b64decode(frame['jpeg'],validate=True)
                if len(raw) > 600000:
                    raise ValueError('frame too large')
                with Image.open(io.BytesIO(raw)) as source:
                    if source.format != 'JPEG' or max(source.size) > 640 or min(source.size) < 32:
                        raise ValueError('invalid image')
                    im = source.convert('RGB')
                images.append(im)
                frame['image'] = im
        except (ValueError,TypeError,KeyError,OSError):
            for im in images:
                im.close()
            raise HTTPException(422,'invalid frames')
        async with lock:
            started = time.monotonic()
            try:
                # Shield GPU work so HTTP cancellation cannot allow a concurrent model call.
                work = asyncio.create_task(asyncio.to_thread(backend.infer,frames))
                try:
                    result = await asyncio.shield(work)
                except asyncio.CancelledError:
                    await work
                    raise
                return dict(request_id=request_id,observed_at=frames[-1]['timestamp'],
                            policy='focus_aware',prediction=result,latency_s=time.monotonic()-started)
            except Exception as exc:
                logging.getLogger(__name__).warning('VLM inference failed: %s', type(exc).__name__)
                raise HTTPException(503,'inference unavailable')
            finally:
                for im in images:
                    im.close()
    from proactive.vlm_benchmark_routes import mount_benchmark
    mount_benchmark(app, backend, auth, lock, runner=benchmark_runner)
    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=8767)
    parser.add_argument('--model',default='models/Qwen3-VL-4B-Instruct')
    parser.add_argument('--token-file',default='outputs/vlm/token.txt')
    parser.add_argument('--preload',action='store_true')
    args = parser.parse_args()
    token = Path(args.token_file).read_text(encoding='utf-8').strip()
    backend = QwenBackend(args.model)
    if args.preload:
        backend.load()
    import uvicorn
    uvicorn.run(create_app(token,backend),host=args.host,port=args.port,access_log=False)


if __name__ == '__main__':
    main()
