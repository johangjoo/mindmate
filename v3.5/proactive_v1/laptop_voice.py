"""Realtime 음성 호스트. 자동 응답 없이 전사와 요청한 문장의 음성만 사용한다."""

import base64
from datetime import datetime, timedelta, timezone
import json
from queue import Empty, Queue
import threading
import time
from typing import Any, Callable


def session_update(voice: str, transcription_model: str, threshold: float) -> dict[str, Any]:
    """기존 모델/인증을 유지하면서 노트북 전용 음성 세션을 설정한다.

    VAD의 자동 답변과 자동 끼어들기를 끈다. 사용자의 '네'에 일반 모델 답변이
    생기지 않으며, 허용 여부는 PermissionManager가 보수적으로 분류한다.
    """
    return {'type': 'session.update', 'session': {'type': 'realtime',
        'output_modalities': ['audio'], 'tools': [], 'tool_choice': 'none',
        'audio': {'input': {'format': {'type': 'audio/pcm', 'rate': 24000},
            'noise_reduction': {'type': 'far_field'},
            'transcription': {'model': transcription_model, 'language': 'ko'},
            'turn_detection': {'type': 'server_vad', 'threshold': threshold,
                'prefix_padding_ms': 300, 'silence_duration_ms': 600,
                'create_response': False, 'interrupt_response': False}},
            'output': {'format': {'type': 'audio/pcm', 'rate': 24000}, 'voice': voice}}}}


class ResponseAudioBuffer:
    """응답 하나의 PCM만 제한된 크기로 모은다. 다른 응답/중복 done는 무시한다."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        self.response_id: str | None = None
        self.output_id: str | None = None
        self._data = bytearray()
        self._failed = False

    def start(self, response_id: str, output_id: str) -> bool:
        if self.response_id is not None:
            return False
        self.response_id, self.output_id = response_id, output_id
        self._data.clear()
        self._failed = False
        return True

    def append(self, response_id: str, data: bytes) -> bool:
        if response_id != self.response_id:
            return False
        if len(data) % 2 or len(self._data) + len(data) > self.max_bytes:
            self._failed = True
            self._data.clear()
        elif not self._failed:
            self._data.extend(data)
        return not self._failed

    def finish(self, response_id: str, completed: bool) -> tuple[str, bytes | None] | None:
        if self.response_id is None or response_id != self.response_id:
            return None
        result = (self.output_id, bytes(self._data) if completed and not self._failed and self._data else None)
        self.response_id = self.output_id = None
        self._data.clear()
        return result


def play_pcm(pcm: bytes, device: int | None, stop: threading.Event,*,
             on_started: Callable[[dict],None] | None = None) -> bool:
    """생성 완료가 아니라 실제 PortAudio 버퍼 drain 이후 성공을 반환한다.

    장치가 24kHz를 지원하지 않으면 기본 출력 주파수로 보간한다. underflow나
    종료 요청은 전달 실패로 기록한다. 소리가 사용자의 귀에 닿았는지는 보장하지 않는다.
    """
    import numpy as np
    import sounddevice as sd
    if not pcm or len(pcm) % 2 or stop.is_set():
        return False
    rate = 24000
    try:
        sd.check_output_settings(device=device, channels=1, dtype='int16', samplerate=rate)
    except sd.PortAudioError:
        rate = int(sd.query_devices(device, 'output')['default_samplerate'])
    data = np.frombuffer(pcm, dtype='<i2')
    if rate != 24000:
        count = round(len(data) * rate / 24000)
        data = np.interp(np.arange(count) * 24000 / rate, np.arange(len(data)), data).astype('int16')
    if on_started is not None:
        return _play_timed(data,rate,device,stop,on_started)
    stream = sd.OutputStream(device=device, channels=1, samplerate=rate, dtype='int16')
    successful = True
    try:
        stream.start()
        for offset in range(0, len(data), 4096):
            if stop.is_set():
                stream.abort()
                return False
            if stream.write(data[offset:offset + 4096].reshape(-1, 1)):
                successful = False
        stream.stop()  # 대기 중인 버퍼의 재생 완료를 기다린다. close만 하면 소리가 잘릴 수 있다.
        return successful
    finally:
        stream.close()


def _play_timed(data,rate: int,device: int | None,stop: threading.Event,on_started: Callable[[dict],None]) -> bool:
    """첫 출력 callback의 DAC 시각을 기록한다. 실시간 callback에서는 로그/DB I/O를 하지 않는다."""
    import sounddevice as sd
    finished=threading.Event();offset=0;first=None;underflow=False
    def callback(out,frames,timing,status):
        nonlocal offset,first,underflow
        out.fill(0)
        if stop.is_set():raise sd.CallbackStop()
        count=min(frames,len(data)-offset)
        out[:count,0]=data[offset:offset+count]
        if first is None and count:
            first=(time.time()+timing.outputBufferDacTime-timing.currentTime,
                   timing.outputBufferDacTime,timing.currentTime)
        underflow|=bool(status)
        offset+=count
        if offset>=len(data):raise sd.CallbackStop()
    stream=sd.OutputStream(device=device,channels=1,samplerate=rate,dtype='int16',
                           callback=callback,finished_callback=finished.set)
    reported=False;deadline=time.monotonic()+len(data)/rate+10
    try:
        stream.start()
        while True:
            if first is not None and not reported:
                at,dac,current=first
                on_started(dict(audio_started_at=datetime.fromtimestamp(at,timezone.utc).isoformat(),
                    timing_source='portaudio_dac',output_buffer_dac_time=dac,callback_current_time=current,
                    acoustic_confirmation=False))
                reported=True
            if finished.is_set():return offset==len(data) and not underflow and not stop.is_set()
            if stop.is_set() or time.monotonic()>=deadline:
                stream.abort();return False
            finished.wait(.01)
    finally:stream.close()


class LaptopVoice:
    """전용 음성 연결을 기존 ProactiveRuntime에 연결한다. 기존 RealtimeClient는 변경하지 않는다."""

    def __init__(self, settings: Any, emit: Callable[[dict[str, Any]], None],
                 play: Callable[[bytes, int | None, threading.Event], bool] = play_pcm) -> None:
        self.settings, self.emit, self.play = settings, emit, play
        self.runtime = None
        self._ws = None
        self._ws_thread = None
        self._player = None
        self._ready, self.stop = threading.Event(), threading.Event()
        self._send_lock, self._state_lock = threading.Lock(), threading.Lock()
        self._speech = False
        self._muted_until = 0.0
        self._playing = False
        self._ready_since = 0.0
        self._requested_output: str | None = None
        self._requested_at = 0.0
        self._input_cutoff: datetime | None = None
        self._audio = ResponseAudioBuffer(round(settings.max_output_seconds * 24000 * 2))
        self._play_queue: Queue[tuple[str, bytes]] = Queue(maxsize=2)
        self.last_error: str | None = None

    def connect(self) -> None:
        """기존 설정에서 인증을 읽는다. 키와 서버의 오류 원문을 로그에 출력하지 않는다."""
        import websocket
        from config import API_KEY, WS_URL, REALTIME_HEADERS
        if not API_KEY:
            raise RuntimeError('기존 MindMate의 OPENAI_API_KEY가 설정되지 않았습니다.')
        self._ws = websocket.WebSocketApp(WS_URL, header=REALTIME_HEADERS,
            on_open=self._on_open, on_message=self._on_message,
            on_close=self._on_close, on_error=self._on_error)
        self._player = threading.Thread(target=self._play_loop, name='ProactiveSpeaker', daemon=True)
        self._player.start()
        self._ws_thread = threading.Thread(target=self._ws.run_forever,
            kwargs={'ping_interval': 20, 'ping_timeout': 10}, name='ProactiveVoiceSocket', daemon=True)
        self._ws_thread.start()
        if not self._ready.wait(15):
            self.close()
            raise RuntimeError('음성 세션을 준비하지 못했습니다. 인증/네트워크/모델 접근 권한을 확인하세요.')

    def _connection_ready(self) -> bool:
        return self._ready.is_set() and not self.stop.is_set()

    def is_ready(self) -> bool:
        """새 질문/알림 요청은 생성/재생/큐 대기가 없는 상태에서만 접수한다."""
        with self._state_lock:
            return (self._connection_ready() and self._requested_output is None
                    and not self._playing and self._play_queue.empty())

    def audio_ready(self, captured_at: datetime | None = None) -> bool:
        with self._state_lock:
            captured_at = captured_at or datetime.now(timezone.utc)
            return (self._connection_ready() and not self._playing and time.monotonic() >= self._muted_until
                    and (self._input_cutoff is None or captured_at >= self._input_cutoff)
                    and time.monotonic() - self._ready_since >= .8)

    def speech_active(self) -> bool:
        with self._state_lock:
            return self._speech

    def send_event(self, event: dict[str, Any]) -> None:
        """실패를 숨기지 않고 Adapter에 전달한다. 인증값은 출력하지 않는다."""
        if not self._connection_ready():
            raise ConnectionError('음성 연결이 준비되지 않았습니다.')
        output = event.get('type') == 'response.create'
        if output:
            with self._state_lock:
                if self._requested_output is not None or self._playing or not self._play_queue.empty():
                    raise ConnectionError('기존 음성을 생성하거나 재생 중입니다.')
                self._requested_output = event.get('event_id') or 'pending-output'
                self._requested_at = time.monotonic()
        try:
            with self._send_lock:
                self._ws.send(json.dumps(event, ensure_ascii=False))
        except BaseException:
            if output:
                with self._state_lock:
                    self._requested_output = None
            raise
        if output:
            self.emit({'type': 'output_requested', 'output_id': event.get('event_id')})

    def send_audio(self, pcm: bytes, captured_at: datetime | None = None) -> None:
        if self.audio_ready(captured_at):
            self.send_event({'type': 'input_audio_buffer.append', 'audio': base64.b64encode(pcm).decode('ascii')})

    def reset_input(self) -> None:
        if self._connection_ready():
            self.send_event({'type': 'input_audio_buffer.clear'})
        with self._state_lock:
            self._speech = False
            self._input_cutoff = datetime.now(timezone.utc)

    def _on_open(self, ws) -> None:
        ws.send(json.dumps(session_update(self.settings.voice, self.settings.transcription_model,
                                         self.settings.vad_threshold)))

    def _on_message(self, ws, message: str) -> None:
        try:
            self.handle_event(json.loads(message))
        except Exception as exc:
            self.last_error = type(exc).__name__
            self.emit({'type': 'voice_error', 'error': self.last_error})
            self._ready.clear()
            self.stop.set()

    def handle_event(self, event: dict[str, Any]) -> None:
        """수신은 재생과 분리한다. response.done만으로 DELIVERED를 기록하지 않는다."""
        kind = event.get('type')
        if kind == 'session.updated':
            detection = event.get('session', {}).get('audio', {}).get('input', {}).get('turn_detection') or {}
            if detection.get('create_response') is not False or detection.get('interrupt_response') is not False:
                self.last_error = 'automatic_response_not_disabled'
                self.stop.set()
                self._ready.clear()
                self.emit({'type': 'voice_error', 'error': self.last_error})
                return
            with self._state_lock:
                self._ready_since = time.monotonic()
            self._ready.set()
            self.emit({'type': 'voice_ready'})
            return
        if kind == 'error':
            self.last_error = str(event.get('error', {}).get('code') or 'realtime_error')
            self.emit({'type': 'voice_error', 'error': self.last_error})
            self._ready.clear()
            self.stop.set()
            return
        if not self.runtime:
            return
        if kind in {'input_audio_buffer.speech_started', 'input_audio_buffer.speech_stopped'}:
            if not self.audio_ready():
                return
            with self._state_lock:
                self._speech = kind.endswith('speech_started')
        result = self.runtime.on_realtime_event(event)
        if result is not None:
            self.emit({'type': 'permission_response', **result})
        if kind == 'conversation.item.input_audio_transcription.completed':
            # 기본 대화가 무제한 증가하지 않도록 처리한 입력 item을 삭제한다.
            if event.get('item_id') and self._connection_ready():
                self.send_event({'type': 'conversation.item.delete', 'item_id': event['item_id']})
        elif kind == 'conversation.item.input_audio_transcription.failed':
            self.emit({'type': 'transcription_failed'})
        elif kind == 'response.created':
            response_id = event.get('response', {}).get('id')
            output_id = self.runtime.output_for_response(response_id)
            if output_id:
                record = self.runtime.agent.logger.get(output_id)
                active = self.runtime.agent.permission.active()
                authorized = (record.get('output_kind') in ('DIRECT', 'DIALOGUE') and self.runtime.agent.companion is not None
                              or active and record.get('probe_id') == active['probe_id'])
                if (authorized and record.get('delivery_status') in {'SENDING', 'ACCEPTED'}):
                    if not self._audio.start(response_id, output_id):
                        self.runtime.agent.confirm_delivery(output_id, delivered=False)
                        self.send_event({'type': 'response.cancel', 'response_id': response_id})
        elif kind == 'response.output_audio.delta':
            response_id = event.get('response_id')
            if response_id == self._audio.response_id:
                try:
                    data = base64.b64decode(event.get('delta', ''), validate=True)
                except (ValueError, TypeError):
                    data = b'x'  # 홀수 바이트로 표시해 재생을 차단한다.
                self._audio.append(response_id, data)
        elif kind == 'response.done':
            response = event.get('response', {})
            completed = self._audio.finish(response.get('id'), response.get('status') == 'completed')
            if completed:
                output_id, pcm = completed
                if pcm is None:
                    self.runtime.agent.confirm_delivery(output_id, delivered=False)
                else:
                    self._play_queue.put_nowait((output_id, pcm))
            mapped_output = self.runtime.output_for_response(response.get('id'))
            with self._state_lock:
                matched = mapped_output is not None and mapped_output == self._requested_output
                if matched:
                    self._requested_output = None
            # 후보 취소로 버퍼를 시작하지 않았어도 서버의 종료는 출력 예약을 해제한다.
            if matched and completed is None:
                self.reject_unplayed(mapped_output)

    def _play_loop(self) -> None:
        while not self.stop.is_set():
            try:
                output_id, pcm = self._play_queue.get(timeout=.2)
            except Empty:
                continue
            try:
                self.play_output(output_id, pcm)
            except Exception as exc:
                self.last_error = type(exc).__name__
                self.emit({'type': 'playback_error', 'error': self.last_error})
                self.stop.set()

    def release_stale_output(self, timeout: float) -> str | None:
        """response.done이 오지 않은 출력 예약을 timeout 뒤 해제한다. 재생 중/재생 대기 출력은 건드리지 않는다.

        해제한 출력은 미전달로 확정되어 이후 도착한 생성 음성이 재생 gate를 통과하지 못한다.
        허락 질문 사전 생성(prepare-)은 별도 timeout이 처리한다.
        """
        with self._state_lock:
            output = self._requested_output
            if (output is None or output.startswith('prepare-') or self._playing or not self._play_queue.empty()
                    or time.monotonic() - self._requested_at < timeout):
                return None
            self._requested_output = None
            response_id = self._audio.response_id if self._audio.output_id == output else None
            if response_id:
                self._audio.finish(response_id, False)
        if response_id and self._connection_ready():
            try:
                self.send_event({'type': 'response.cancel', 'response_id': response_id})
            except Exception:
                pass
        if self.runtime:
            try:
                self.reject_unplayed(output)
            except ValueError:
                pass  # 기록이 없는 예약(호스트 placeholder)은 해제만 한다.
        self.emit({'type': 'output_request_expired', 'output_id': output})
        return output

    def reject_unplayed(self, output_id: str) -> None:
        """이 호스트가 한 번도 재생하지 않은 출력만 미전달로 확정한다.

        늦은 생성의 UNKNOWN을 정리하되 이미 재생 중이거나 DELIVERED인 기록은
        변경하지 않는다. 원자적으로 다시 읽어 다른 thread의 ACK를 보존한다.
        """
        agent = self.runtime.agent
        with agent._lock, agent.store.transaction():
            record = agent.logger.get(output_id)
            if (record.get('delivery_status') in {'SENDING', 'ACCEPTED', 'UNKNOWN'}
                    and not record.get('playback_started_at')):
                agent.confirm_delivery(output_id, delivered=False)

    def play_output(self, output_id: str, pcm: bytes) -> None:
        """첫 표본 직전에 상황을 재확인하고 버퍼 재생 완료 후 실제 ACK를 기록한다."""
        with self._state_lock:
            if not self._connection_ready() or self._playing:
                return
            self._playing = True
        delivered = False
        prepared = False
        try:
            # 생성 예약을 놓고 재생 gate를 검사하는 틈에도 새 출력이 끼어들지 않게 한다.
            prepared = self.runtime.agent.prepare_playback(output_id)
            if not prepared:
                self.reject_unplayed(output_id)
                return
            self.reset_input()
            record = self.runtime.agent.logger.get(output_id)
            self.emit({'type': 'speaking', 'output_kind': record['output_kind'], 'output_id': output_id})
            delivered = self.play(pcm, self.settings.speaker_index, self.stop)
        except Exception as exc:
            self.emit({'type': 'playback_error', 'error': type(exc).__name__})
        finally:
            with self._state_lock:
                self._muted_until = time.monotonic() + self.settings.echo_tail_seconds
                self._input_cutoff = datetime.now(timezone.utc) + timedelta(seconds=self.settings.echo_tail_seconds)
                self._playing = False
            if prepared:
                self.runtime.agent.confirm_delivery(output_id, delivered=delivered)
                self.emit({'type': 'delivery', 'output_id': output_id, 'delivered': delivered})

    def _on_error(self, ws, error) -> None:
        self.last_error = type(error).__name__
        self._ready.clear()
        self.stop.set()
        self.emit({'type': 'voice_error', 'error': self.last_error})

    def _on_close(self, ws, code, reason) -> None:
        self._ready.clear()
        self.stop.set()

    def close(self) -> None:
        """자동 재접속으로 오래된 허용 응답을 재사용하지 않고 명확히 종료한다."""
        self.stop.set()
        self._ready.clear()
        if self._ws:
            self._ws.close()
        for worker in (self._ws_thread, self._player):
            if worker and worker is not threading.current_thread():
                worker.join(timeout=5)
        # 정상 종료 시 재생하지 않은 출력을 불명 상태로 남기지 않는다.
        if self.runtime:
            pending = self._audio.finish(self._audio.response_id, False)
            if pending:
                self.reject_unplayed(pending[0])
            while not self._play_queue.empty():
                output_id, _ = self._play_queue.get_nowait()
                self.reject_unplayed(output_id)
            if self._requested_output:
                self.reject_unplayed(self._requested_output)
                self._requested_output = None
