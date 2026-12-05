"""Bounded HTTP transport for a device without CUDA. No local fallback."""
import base64
from collections.abc import Callable
from http.client import HTTPException
import json
import os
import threading
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from uuid import uuid4

from .intent_protocol import (MAX_FRAME_EDGE, MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES,
                              POLICIES, SCORE_POLICIES, unique_pairs, validate_frames)
# V1 공용 모듈 재사용. mindmate 패키지 실행(main.py 패키지 모드)과 프로젝트 루트 실행을 모두 지원한다.
if __package__.startswith('mindmate.'):
    from ..proactive_v1.vlm_process import VLMWorkerError
else:
    from proactive_v1.vlm_process import VLMWorkerError


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RemoteVisualIntentProcess:
    def __init__(self, url: str, token: str, *, decision_policy: str = 'focus_aware',
                 timeout: float = 15) -> None:
        parts = urlsplit(url)
        if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password
                or parts.query or parts.fragment or parts.path not in ('', '/')):
            raise ValueError('invalid_vlm_server_url')
        if not token or any(c.isspace() for c in token) or decision_policy not in POLICIES:
            raise ValueError('remote_token_and_policy_required')
        if not 0 < timeout <= 60:
            raise ValueError('invalid_remote_timeout')
        self.url, self._token, self.decision_policy = url.rstrip('/'), token, decision_policy
        self.timeout = timeout
        self.process = None
        self.metadata = None
        self._closed = threading.Event()
        self._inference = threading.Lock()
        # No ambient HTTP proxy and no redirect that could forward credentials.
        self._http = build_opener(ProxyHandler({}), _NoRedirect())

    def _request(self, path: str, payload: dict | None = None) -> dict:
        if self._closed.is_set():
            raise VLMWorkerError('worker_closed')
        body = None if payload is None else json.dumps(payload, allow_nan=False).encode('utf-8')
        if body is not None and len(body) > MAX_REQUEST_BYTES:
            raise ValueError('request_too_large')
        request = Request(self.url + path, data=body, headers={
            'Authorization': 'Bearer ' + self._token, 'Content-Type': 'application/json'})
        try:
            with self._http.open(request, timeout=self.timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ValueError('response_too_large')
            result = json.loads(raw, object_pairs_hook=unique_pairs)
            if not isinstance(result, dict) or self._closed.is_set():
                raise ValueError('invalid_response')
            return result
        except HTTPError as error:
            error.close()
            code = f'remote_http_{error.code}' if self.decision_policy in SCORE_POLICIES else 'remote_unavailable'
            raise VLMWorkerError(code) from None
        except (OSError, HTTPException) as error:
            if self.decision_policy in SCORE_POLICIES and isinstance(getattr(error, 'reason', error), TimeoutError):
                raise VLMWorkerError('remote_timeout') from None
            raise VLMWorkerError('remote_unavailable') from None
        except (ValueError, RecursionError):
            code = 'remote_invalid_result' if self.decision_policy in SCORE_POLICIES else 'remote_unavailable'
            raise VLMWorkerError(code) from None

    def start(self) -> None:
        status = self._request('/v1/status')
        if status.get('protocol') != 1 or status.get('decision_policy') != self.decision_policy:
            raise VLMWorkerError('remote_policy_mismatch')
        self.metadata = dict(transport='http', decision_policy=self.decision_policy, protocol=1)

    def infer(self, frames: list[dict], *, on_encoded_frames: Callable[[list[dict]], None] | None = None) -> dict:
        if not self._inference.acquire(blocking=False):
            raise VLMWorkerError('worker_busy')
        try:
            if self._closed.is_set() or self.metadata is None:
                raise VLMWorkerError('worker_not_ready')
            validate_frames(frames)
            import cv2
            encoded_frames = []
            for frame in frames:
                image = frame['image']
                height, width = image.shape[:2]
                scale = min(1, MAX_FRAME_EDGE / max(height, width))
                if scale < 1:
                    image = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))))
                ok, encoded = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 90])
                if not ok:
                    raise ValueError('image_encode_failed')
                encoded_frames.append((frame['timestamp'], encoded.tobytes()))
            if on_encoded_frames is not None:
                on_encoded_frames([dict(timestamp=float(t), jpeg=jpeg) for t, jpeg in encoded_frames])
            payload = [dict(timestamp=t, jpeg=base64.b64encode(jpeg).decode('ascii'))
                       for t, jpeg in encoded_frames]
            request_id = uuid4().hex
            response = self._request('/v1/visual-intent', dict(id=request_id, frames=payload,
                                                            decision_policy=self.decision_policy))
            result = response.get('result')
            # 다른 요청/정책/시각의 응답은 연결 자체를 믿을 수 없으므로 장애로 처리한다.
            if (response.get('id') != request_id or response.get('decision_policy') != self.decision_policy
                    or response.get('timestamps') != [f['timestamp'] for f in frames]
                    or not isinstance(result, dict) or not isinstance(result.get('raw'), str)
                    or len(result['raw']) > 16384):
                raise VLMWorkerError('remote_invalid_result')
            # 모델 출력 형식 오류는 이번 분석만 무효다. 오류 표시를 남겨 허락으로 쓰이지 않게 한다.
            from .visual_intent import parse_intent
            parsed = parse_intent(result['raw'], decision_policy=self.decision_policy)
            error = result.get('error')
            if not error and result.get('hit_token_limit', False) is not False:
                error = 'token_limit'
            if not error and parsed.error:
                error = parsed.error if self.decision_policy in SCORE_POLICIES else 'invalid_model_output'
            if not error and self.decision_policy == 'focus_aware' and parsed.attention is None:
                error = 'invalid_model_output'
            if self.decision_policy in SCORE_POLICIES:
                result = dict(result, prediction=None if error else parsed.prediction())
            if error:
                return dict(result, error=str(error)[:80] or 'invalid_model_output')
            return result
        finally:
            self._inference.release()

    def close(self) -> None:
        self._closed.set()


def create_intent_worker(settings, decision_policy: str):
    url = os.environ.get('MINDMATE_VLM_SERVER_URL', '').strip()
    if url:
        return RemoteVisualIntentProcess(url, os.environ.get('MINDMATE_VLM_SERVER_TOKEN', '').strip(),
            decision_policy=decision_policy, timeout=min(settings.inference_timeout_seconds, 15))
    from .visual_intent_process import VisualIntentProcess
    return VisualIntentProcess(settings, decision_policy=decision_policy)
