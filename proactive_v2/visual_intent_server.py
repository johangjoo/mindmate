"""GPU PC entry point. Only frames cross this API; Task and audio stay on device."""
import argparse
import base64
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import threading

from .intent_protocol import (MAX_FRAME_EDGE, MAX_REQUEST_BYTES, POLICIES, SCORE_POLICIES,
                              unique_pairs, validate_frames)


class _InferenceServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, token, factory, policy):
        self.token, self.factory, self.policy = token, factory, policy
        self.worker = None
        self.gate = threading.Lock()
        self.lifecycle = threading.Lock()
        self.stopping = threading.Event()
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(address, _Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def infer(self, frames):
        # Caller holds gate. Failed workers are recreated on the next request.
        try:
            with self.lifecycle:
                if self.stopping.is_set():
                    raise RuntimeError('server_closed')
                starting = self.worker is None
                if starting:
                    self.worker = self.factory()
                worker = self.worker
            if starting:
                worker.start()
            return worker.infer(frames)
        except Exception:
            with self.lifecycle:
                worker, self.worker = self.worker, None
            if worker is not None:
                worker.close()
            raise

    def server_close(self):
        self.stopping.set()
        with self.lifecycle:
            worker, self.worker = self.worker, None
        if worker is not None:
            worker.close()
        super().server_close()


class _Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, *args):
        pass  # No images, authorization, request paths or user data in HTTP logs.

    def _reply(self, status, value):
        body = json.dumps(value, allow_nan=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def _authorized(self):
        actual = self.headers.get('Authorization', '').encode('utf-8')
        if not hmac.compare_digest(actual, ('Bearer ' + self.server.token).encode('utf-8')):
            self._reply(401, dict(error='unauthorized'))
            return False
        return True

    def do_GET(self):
        if not self._authorized():
            return
        if self.path != '/v1/status':
            self._reply(404, dict(error='not_found'))
            return
        self._reply(200, dict(protocol=1, decision_policy=self.server.policy))

    def do_POST(self):
        if not self._authorized():
            return
        if self.path != '/v1/visual-intent':
            self._reply(404, dict(error='not_found'))
            return
        if not self.server.gate.acquire(blocking=False):
            self._reply(503, dict(error='model_busy'))
            return
        try:
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if self.headers.get('Transfer-Encoding') or not 0 < length <= MAX_REQUEST_BYTES:
                    self._reply(413, dict(error='request_size'))
                    return
                request = json.loads(self.rfile.read(length), object_pairs_hook=unique_pairs)
                if (set(request) != {'id', 'frames', 'decision_policy'}
                        or not isinstance(request['id'], str) or not 1 <= len(request['id']) <= 64
                        or request['decision_policy'] != self.server.policy):
                    raise ValueError('invalid_request')
                frames = _decode_frames(request['frames'])
            except (ValueError, TypeError, KeyError, OSError):
                self._reply(400, dict(error='invalid_request'))
                return
            try:
                result = self.server.infer(frames)
                # Expose only the result contract, never local paths or backend metadata.
                keys = ('raw', 'error', 'hit_token_limit', 'latency_s', 'output_tokens', 'issues')
                if self.server.policy in SCORE_POLICIES:
                    keys += ('prediction',)
                result = {key: result[key] for key in keys if key in result}
                self._reply(200, dict(id=request['id'], decision_policy=self.server.policy,
                    timestamps=[f['timestamp'] for f in frames], result=result))
            except Exception:
                self._reply(503, dict(error='model_unavailable'))
        finally:
            self.server.gate.release()


def _decode_frames(items):
    validate_frames(items)
    from PIL import Image
    import numpy as np
    frames = []
    for item in items:
        if set(item) != {'timestamp', 'jpeg'}:
            raise ValueError('image_required')
        data = base64.b64decode(item['jpeg'], validate=True)
        with Image.open(io.BytesIO(data)) as image:
            if image.format != 'JPEG' or max(image.size) > MAX_FRAME_EDGE:
                raise ValueError('image_size')
            frames.append(dict(timestamp=item['timestamp'], image=np.asarray(image.convert('RGB'))[:, :, ::-1].copy()))
    return frames


def create_server(address, token: str, worker_factory, decision_policy: str = 'focus_aware'):
    if len(token) < 24 or any(c.isspace() for c in token) or decision_policy not in POLICIES:
        raise ValueError('server_token_minimum_24_characters_and_valid_policy_required')
    return _InferenceServer(address, token, worker_factory, decision_policy)


def main(*, fixed_policy: str | None = None) -> None:
    from dataclasses import replace
    import sys
    if __package__.startswith('mindmate.'):
        from ..proactive_v1.vlm_config import VLMSettings
    else:
        from proactive_v1.vlm_config import VLMSettings
    from .visual_intent_process import VisualIntentProcess
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--python', help='Python with CUDA/Qwen dependencies')
    parser.add_argument('--policy', choices=(fixed_policy,) if fixed_policy else POLICIES,
                        default=fixed_policy or 'focus_aware')
    args = parser.parse_args()
    python_executable = os.path.abspath(args.python) if args.python is not None else sys.executable
    settings = replace(VLMSettings(), python_executable=python_executable, max_pixels=262144, max_new_tokens=160)
    server = create_server((args.host, args.port), os.environ.get('MINDMATE_VLM_SERVER_TOKEN', ''),
                           lambda: VisualIntentProcess(settings, decision_policy=args.policy), args.policy)
    print('MindMate visual inference server listening; model loads on first request.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
