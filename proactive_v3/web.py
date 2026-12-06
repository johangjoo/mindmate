"""브라우저로 실행하는 로컬 V3 관측 전용 화면과 GPU 추론 서버."""
import argparse
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import secrets
import time
from typing import Callable
import webbrowser

from proactive_v1.vlm_config import VLMSettings
from proactive_v2.intent_protocol import MAX_REQUEST_BYTES, SCORE_POLICIES, unique_pairs
from proactive_v2.score_policy import THRESHOLDS, evaluate
from proactive_v2.visual_intent import ATTENTION_LEVELS, parse_intent
from proactive_v2.visual_intent_process import VisualIntentProcess
from proactive_v2.visual_intent_server import _Handler, _decode_frames, create_server
from .camera import _model_error_reason, _quality_guard


STATIC = Path(__file__).with_name('site')
ASSETS = {'/': ('index.html', 'text/html'), '/index.html': ('index.html', 'text/html'),
          '/style.css': ('style.css', 'text/css'), '/ui.js': ('ui.js', 'text/javascript'),
          '/camera.js': ('camera.js', 'text/javascript')}


def compare(score: object, attention: str, hold: str | None = None) -> dict:
    return {level: asdict(evaluate(score, attention, level, block_reason=hold)) for level in THRESHOLDS}


class WebHandler(_Handler):
    def _reply(self, status: int, value: dict) -> None:
        if self.path.startswith('/api/'):
            value = dict(value, decision_policy=self.server.policy)
        super()._reply(status, value)

    def end_headers(self) -> None:
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Permissions-Policy', 'camera=(self), microphone=()')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                         "object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        super().end_headers()

    def _local(self, *, require_origin: bool = False) -> bool:
        port = self.server.server_port
        host = self.headers.get('Host')
        if (host not in (f'127.0.0.1:{port}', f'localhost:{port}') or
                require_origin and self.headers.get('Origin') != 'http://' + host):
            self._reply(403, dict(error='이 PC에서 연 테스트 화면을 사용하세요.'))
            return False
        return True

    def do_GET(self) -> None:
        if not self._local():
            return
        if self.path.startswith('/v1/'):
            return super().do_GET()
        if self.path == '/api/settings':
            return self._reply(200, dict(thresholds=THRESHOLDS, default_level='medium'))
        if self.path not in ASSETS:
            return self._reply(404, dict(error='페이지를 찾을 수 없습니다.'))
        file, mime = ASSETS[self.path]
        body = (STATIC / file).read_bytes()
        if file == 'index.html':
            version = self.server.policy.removeprefix('score_').upper().replace('_', '.')
            body = body.replace(b'{{version}}', version.encode('ascii'))
            body = body.replace(b'{{policy}}', self.server.policy.encode('ascii'))
        self.send_response(200)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if self.path.startswith('/v1/'):
            if self._local():
                super().do_POST()
            return
        if not self._local(require_origin=True):
            return
        if self.path not in ('/api/mock', '/api/observe'):
            return self._reply(404, dict(error='지원하지 않는 요청입니다.'))
        if self.headers.get_content_type() != 'application/json':
            return self._reply(415, dict(error='JSON 형식이 필요합니다.'))
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if self.headers.get('Transfer-Encoding') or not 0 < size <= MAX_REQUEST_BYTES:
                return self._reply(413, dict(error='요청 크기가 허용 범위를 벗어났습니다.'))
            body = json.loads(self.rfile.read(size), object_pairs_hook=unique_pairs)
            if not isinstance(body, dict):
                raise ValueError('object_required')
            # 정책 필드를 보내지 않던 V3 페이지도 같은 포트를 계속 사용할 수 있다.
            if body.get('decision_policy', 'score_v3') != self.server.policy:
                return self._reply(409, dict(error='서버의 관측 정책이 바뀌었습니다. 페이지를 새로고침하세요.'))
            if self.path == '/api/mock':
                return self._mock(body)
            return self._observe(body)
        except (KeyError, ValueError, TypeError, OSError, RecursionError):
            self._reply(400, dict(error='입력 형식이나 프레임 촬영 간격을 확인하세요.'))

    def _mock(self, body: dict) -> None:
        attention = body['attention']
        if (attention not in ATTENTION_LEVELS or
                any(type(body[k]) is not bool for k in ('speaking', 'dnd', 'has_task'))):
            raise ValueError('invalid_mock')
        hold = None
        if body['speaking']:
            hold = '사용자 발화 중'
        elif body['dnd']:
            hold = '방해금지'
        elif not body['has_task']:
            hold = '전달할 Task 없음'
        levels = compare(body.get('score'), attention, hold)
        valid = levels['medium']['passed'] is not None
        self._reply(200, dict(score=body['score'] if valid else None, attention=attention,
                              levels=levels, decided_at=time.time()))

    def _observe(self, body: dict) -> None:
        request_id = body['id']
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 100:
            raise ValueError('request_id')
        if not self.server.gate.acquire(blocking=False):
            return self._reply(503, dict(error='GPU가 앞선 관측을 처리하고 있습니다.'))
        try:
            frames = _decode_frames(body['frames'])
            guard = _quality_guard()
            for frame in frames:
                if guard.check(frame['image'], frame['timestamp']):
                    return self._reply(422, dict(error='영상이 어둡거나 가려졌거나 정지해 있어 판정을 보류합니다.'))
            try:
                returned = self.server.infer(frames)
            except Exception:
                return self._reply(503, dict(error='GPU 모델 실행 실패 · 모델 경로와 CUDA 환경을 확인하세요.'))
            parsed = parse_intent(returned.get('raw', ''), decision_policy=self.server.policy)
            error = 'token_limit' if returned.get('hit_token_limit') else returned.get('error') or parsed.error
            if error:
                return self._reply(422, dict(error=_model_error_reason(error)))
            hold = '관측 설명 길이 오류' if 'length_contract' in parsed.issues else None
            self._reply(200, dict(parsed.prediction(), id=request_id, decided_at=time.time(),
                                  levels=compare(parsed.score, parsed.attention, hold)))
        finally:
            self.server.gate.release()


def create_web_server(port: int, worker_factory: Callable, decision_policy: str = 'score_v3'):
    if decision_policy not in SCORE_POLICIES:
        raise ValueError('unsupported score policy')
    token = os.environ.get('MINDMATE_VLM_SERVER_TOKEN') or secrets.token_urlsafe(36)
    server = create_server(('127.0.0.1', port), token, worker_factory, decision_policy)
    server.RequestHandlerClass = WebHandler
    return server


def main(*, fixed_policy: str | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', choices=(fixed_policy,) if fixed_policy else SCORE_POLICIES,
                        default=fixed_policy or 'score_v3')
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--python', help='CUDA/Qwen 모델 워커의 Python 경로')
    parser.add_argument('--no-browser', action='store_true', help='브라우저 자동 열기 생략')
    args = parser.parse_args()
    settings = replace(VLMSettings(), max_pixels=262144, max_new_tokens=160)
    if args.python:
        settings = replace(settings, python_executable=str(Path(args.python).resolve()))
    server = create_web_server(args.port, lambda: VisualIntentProcess(settings, decision_policy=args.policy), args.policy)
    url = f'http://127.0.0.1:{server.server_port}/'
    try:
        if not args.no_browser:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
