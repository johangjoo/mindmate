"""Authenticated test endpoint sharing the normal VLM's single-flight lock."""
import asyncio
import base64
import io
import json
import time

from fastapi import HTTPException, Request

from proactive.benchmark_protocol import SCHEMA, validate_benchmark_request
from proactive.intent_protocol import MAX_REQUEST_BYTES, unique_pairs
from proactive.vlm_benchmark import BenchmarkRunner


def mount_benchmark(app, backend, auth, lock, *, runner=None):
    runner = runner or BenchmarkRunner(backend)

    @app.post('/v1/benchmark')
    async def benchmark(request: Request):
        auth(request)
        if lock.locked():
            raise HTTPException(503, 'busy')
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > MAX_REQUEST_BYTES:
                raise HTTPException(413, 'request too large')
        started = time.perf_counter()  # Entire request body has arrived.
        images = []
        try:
            data = json.loads(body, object_pairs_hook=unique_pairs)
            variant, frames = validate_benchmark_request(data)
            if not -2 <= time.time()-frames[-1]['timestamp'] <= 20:
                raise ValueError('stale_capture')
            from PIL import Image
            for frame in frames:
                raw = base64.b64decode(frame['jpeg'], validate=True)
                if len(raw) > 600000:
                    raise ValueError('image_size')
                with Image.open(io.BytesIO(raw)) as source:
                    if source.format != 'JPEG' or max(source.size) > 640 or min(source.size) < 32:
                        raise ValueError('image_dimensions')
                    image = source.convert('RGB')
                images.append(image)
                frame['image'] = image
        except (ValueError, TypeError, KeyError, OSError):
            for image in images:
                image.close()
            raise HTTPException(422, 'invalid benchmark observation') from None
        decoded = time.perf_counter()
        try:
            if lock.locked():
                raise HTTPException(503, 'busy')
            async with lock:
                work = asyncio.create_task(asyncio.to_thread(runner.infer, variant, frames))
                try:
                    result = await asyncio.shield(work)
                except asyncio.CancelledError:
                    await work
                    raise
                except Exception:
                    raise HTTPException(503, 'benchmark unavailable') from None
                return dict(schema=SCHEMA, request_id=data['request_id'], variant=variant,
                            observed_at=frames[-1]['timestamp'], frame_count=len(frames),
                            decode_s=decoded-started, server_s=time.perf_counter()-started, **result)
        finally:
            for image in images:
                image.close()
