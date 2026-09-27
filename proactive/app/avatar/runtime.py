"""로컬 HTTP/WS 서버와 주시 정책을 연결한다. 렌더링·카메라·추론은 독립 주기."""

import asyncio
import hashlib
import json
import secrets
import sys
import time
from dataclasses import asdict
from functools import partial

from ..config import load_settings
from .attention import AttentionPolicy, GazeSample
from .input import InputWorkers
from .output import EventLog, build_request, emit_conversation_request
from .vision import Calibration
from .window import AvatarWindow


def load_avatar_settings(root):
    settings = json.loads((root/"config/avatar.json").read_text(encoding="utf-8"))
    for key in ("face_model", "avatar_model", "calibration_file", "log"):
        path = (root/settings[key]).resolve()
        if root.resolve() not in path.parents:
            raise ValueError(f"아바타 경로는 프로젝트 내부여야 합니다: {key}")
    for key in ("face_model", "avatar_model"):
        if not (root/settings[key]).is_file():
            raise FileNotFoundError(f"필수 리소스 없음: {settings[key]}")
    for section, keys in ((settings, ("inference_hz","max_frame_age","audio_max_age")),
                          (settings["gaze"], ("dwell_seconds","missing_grace","away_seconds","cooldown_seconds","max_sample_interval")),
                          (settings["renderer"], ("target_fps","pixel_ratio","camera_distance"))):
        if any(not isinstance(section[k], (int,float)) or not 0 < section[k] < 1e6 for k in keys):
            raise ValueError("시간·주기·렌더링 설정은 유한한 양수여야 합니다.")
    return settings


class AvatarApp:
    def __init__(self, root):
        self.root = root
        self.settings = load_settings(root)
        self.base = load_avatar_settings(root)
        self.token = secrets.token_urlsafe(24)
        self.policy = AttentionPolicy(self.base["gaze"], self.base["max_frame_age"])
        signature = {"camera":self.settings.raw["camera_index"], "capture":self.base["capture"], "coordinates":self.base["coordinates"], "renderer":self.base["renderer"]}
        self.calibration = Calibration(root/self.base["calibration_file"], self.base["gaze"]["calibration_samples"], signature)
        self.workers = InputWorkers(root,self.settings,self.base,self.calibration)
        self.log = EventLog(root/self.base["log"])
        self.clients = {}
        self.status = {"state":"loading", "ready":False}
        self.exit_requested = False
        self.last_calibrated = None

    async def _close_resources(self, runner, window) -> list[Exception]:
        """한 자원 정리가 실패해도 나머지를 모두 정리한다."""
        self.workers.stop.set()
        errors = []
        operations = [ws.close for ws in list(self.clients)]
        if window:
            operations.append(partial(asyncio.to_thread, window.close))
        operations.extend((runner.cleanup, partial(asyncio.to_thread, self.workers.close)))
        for close in operations:
            try:
                await close()
            except Exception as error:
                errors.append(error)
        try:
            self.log.write("shutdown", threads_alive=[t.name for t in self.workers.threads if t.is_alive()],
                           cleanup_errors=[str(error) for error in errors])
        except Exception as error:
            errors.append(error)
        finally:
            try:
                self.log.close()
            except Exception as error:
                errors.append(error)
        return errors

    async def serve(self, *, open_window=True, max_seconds=None):
        from aiohttp import web, WSMsgType
        app = web.Application()

        async def index(request):
            return web.FileResponse(self.root/"avatar_view/index.html")

        async def config(request):
            return web.json_response({"renderer":self.base["renderer"], "coordinates":self.base["coordinates"]})

        async def websocket(request):
            if request.query.get("token") != self.token:
                raise web.HTTPForbidden()
            ws = web.WebSocketResponse(heartbeat=2,max_msg_size=8192)
            await ws.prepare(request)
            self.clients[ws] = {"ready":False,"heartbeat":0.0,"fps":0.0}
            try:
                async for message in ws:
                    if message.type != WSMsgType.TEXT:
                        continue
                    data = json.loads(message.data)
                    kind = data.get("type")
                    if kind == "renderer_status":
                        self.clients[ws] = {"ready":data.get("ready") is True,
                                            "heartbeat":time.monotonic(), "fps":float(data.get("fps",0))}
                        if data.get("error"):
                            self.log.write("renderer_error", detail=str(data["error"])[:1000])
                    elif kind == "calibrate":
                        self.calibration.start(time.monotonic())
                        self.policy.reset_dwell()
                        self.log.write("calibration_started")
                    elif kind == "shutdown":
                        self.exit_requested = True
            finally:
                self.clients.pop(ws,None)
            return ws

        async def debug_page(request):
            if request.query.get("token") != self.token:
                raise web.HTTPForbidden()
            return web.FileResponse(self.root/"avatar_view/debug.html")

        async def debug_image(request):
            if request.query.get("token") != self.token:
                raise web.HTTPForbidden()
            import cv2
            packet = self.workers.frame.get()
            if packet is None or time.monotonic()-packet[0] > self.base["max_frame_age"]:
                raise web.HTTPServiceUnavailable()
            frame = packet[1].copy()
            result = self.workers.result.get()
            if result and abs(packet[0]-result[0].captured_at)<.5:
                for x,y in result[0].features.get("eye_landmarks",[]):
                    cv2.circle(frame,(int(x*frame.shape[1]),int(y*frame.shape[0])),3,(100,255,130),-1)
            ok, image = cv2.imencode(".jpg",frame,[cv2.IMWRITE_JPEG_QUALITY,75])
            return web.Response(body=image.tobytes(), content_type="image/jpeg", headers={"Cache-Control":"no-store"})

        app.router.add_get("/",index)
        app.router.add_get("/config",config)
        app.router.add_get("/ws",websocket)
        app.router.add_get("/status",lambda request:web.json_response(self.status))
        app.router.add_get("/model.vrm",lambda request:web.FileResponse(self.root/self.base["avatar_model"]))
        app.router.add_get("/debug",debug_page)
        app.router.add_get("/debug.jpg",debug_image)
        app.router.add_static("/view/",self.root/"avatar_view")
        runner = web.AppRunner(app,access_log=None)
        window = None
        try:
            await runner.setup()
            site = web.TCPSite(runner,"127.0.0.1",0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            self.url = f"http://127.0.0.1:{port}/?token={self.token}"
            print(f"[AVATAR] {self.url}",flush=True)
            print("[AVATAR] 얼굴·음성 모델 준비 중. 종료는 창의 종료 버튼 또는 Ctrl+C.",flush=True)
            self.log.write("startup", config=self.base, model_sha256=hashlib.sha256((self.root/self.base["avatar_model"]).read_bytes()).hexdigest(),
                           face_sha256=hashlib.sha256((self.root/self.base["face_model"]).read_bytes()).hexdigest())
            self.workers.start()
            if open_window:
                window = AvatarWindow(self.root,self.url,self.base["renderer"])
            started, last_logged, last_features = time.monotonic(), None, 0.0
            while not self.exit_requested:
                now = time.monotonic()
                if window and not window.is_open():
                    break
                if max_seconds and now-started >= max_seconds:
                    break
                if error := self.workers.error.get():
                    self.log.write("input_error", **error)
                    print(f"[상세 오류 기록] {self.root/self.base['log']}", flush=True)
                    raise RuntimeError(error["message"])
                result = self.workers.result.get()
                sample, dnd, inference_ms = result or (GazeSample(0),False,0)
                renderer_ready = any(c["ready"] and now-c["heartbeat"]<2 for c in self.clients.values())
                audio = self.workers.audio.get()
                audio_fresh = audio is not None and now-audio[0]<=self.base["audio_max_age"]
                blocked = ("renderer_disconnected" if not renderer_ready else "audio_unavailable" if not audio_fresh
                           else "conversation" if dnd else "calibrating" if self.calibration.active else "")
                if sample.captured_at != self.last_calibrated:
                    if now-sample.captured_at <= self.base["max_frame_age"]:
                        self.calibration.collect(sample,now)
                    self.last_calibrated = sample.captured_at
                if self.policy.update(sample,now,blocked=blocked):
                    event = build_request(sample,self.policy.accumulated,self.base["conversation_instruction"])
                    self.log.write("conversation_request",event=asdict(event))
                    emit_conversation_request(event)
                fresh = 0 <= now-sample.captured_at <= self.base["max_frame_age"]
                self.status = {"type":"avatar_state", **self.policy.snapshot(), "ready":renderer_ready,
                               "target_id":sample.target_id if fresh else None,
                               "target":sample.target if fresh else None,
                               "quality":sample.quality if fresh else "stale_frame",
                               "looking":sample.valid and sample.looking and fresh,
                               "inference_ms":inference_ms, "frame_age_ms":round((now-sample.captured_at)*1000,1) if sample.captured_at else None,
                               "audio_fresh":audio_fresh, "calibration":self.calibration.message,
                               "calibrating":self.calibration.active,
                               "renderer_fps":max((c["fps"] for c in self.clients.values()),default=0)}
                state_key = (self.policy.state,self.policy.reason,sample.target_id)
                if state_key != last_logged:
                    self.log.write("state_change", **self.status)
                    last_logged = state_key
                if now-last_features >= 1:
                    self.log.write("features",features=sample.features,**self.status)
                    last_features = now
                for ws in list(self.clients):
                    try:
                        await asyncio.wait_for(ws.send_json(self.status),timeout=.1)
                    except (TimeoutError,ConnectionError,RuntimeError):
                        self.clients.pop(ws,None)
                        await ws.close()
                await asyncio.sleep(.05)
            return 0
        finally:
            original_error = sys.exc_info()[0] is not None
            errors = await self._close_resources(runner, window)
            if errors and not original_error:
                raise RuntimeError(f"아바타 종료 정리 실패: {errors[0]}") from errors[0]


def run_avatar(root):
    try:
        return asyncio.run(AvatarApp(root).serve())
    except (RuntimeError,ValueError,OSError) as error:
        print(f"[아바타 오류] {error}",flush=True)
        return 2
