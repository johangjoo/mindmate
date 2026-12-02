from __future__ import annotations

import asyncio
import audioop
import math
import threading
import time
from collections import deque
from collections.abc import Callable

import sounddevice as sd

try:
    from audio.contracts import AudioChunk, AudioFormat
    from audio.device_resolver import resolve_compatible_device
except ModuleNotFoundError:
    from src.audio.contracts import AudioChunk, AudioFormat
    from src.audio.device_resolver import resolve_compatible_device


class SoundDeviceAudioIO:
    # Windows 로컬 환경에서 마이크 입력과 스피커 출력을 동시에 담당하는 구현체입니다.
    # Raw 스트림을 사용해서 PCM16 바이트를 그대로 주고받도록 맞췄습니다.
    def __init__(
        self,
        sample_rate: int = 24000,
        channels: int = 1,
        chunk_ms: int = 100,
        input_device: int | str | None = None,
        output_device: int | str | None = None,
    ) -> None:
        self.format = AudioFormat(
            encoding="pcm16",
            sample_rate=sample_rate,
            channels=channels,
        )
        self._input_sample_rate, resolved_input_device = choose_stream_settings(
            kind="input",
            requested_device=input_device,
            requested_sample_rate=sample_rate,
            channels=channels,
        )
        self._output_sample_rate, resolved_output_device = choose_stream_settings(
            kind="output",
            requested_device=output_device,
            requested_sample_rate=sample_rate,
            channels=channels,
        )
        self._input_chunk_frames = max(1, int(self._input_sample_rate * (chunk_ms / 1000)))
        self._output_chunk_frames = max(1, int(self._output_sample_rate * (chunk_ms / 1000)))
        self._loop: asyncio.AbstractEventLoop | None = None
        self._input_queue: asyncio.Queue[AudioChunk] = asyncio.Queue(maxsize=100)
        self._playback_buffer = bytearray()
        self._playback_spans = deque()
        self._playback_callback = None
        self._pending_playback_callbacks = 0
        self._output_drain_until = 0.0
        self._playback_lock = threading.Lock()
        self._status_callback: Callable[[str], None] | None = None
        self._input_resample_state: tuple[bytes, int] | None = None
        self._output_resample_state: tuple[bytes, int] | None = None
        self._played_output_bytes = 0

        self._input_stream = sd.RawInputStream(
            samplerate=self._input_sample_rate,
            channels=channels,
            dtype="int16",
            blocksize=self._input_chunk_frames,
            device=resolved_input_device,
            callback=self._on_input,
        )
        self._output_stream = sd.RawOutputStream(
            samplerate=self._output_sample_rate,
            channels=channels,
            dtype="int16",
            blocksize=self._output_chunk_frames,
            device=resolved_output_device,
            callback=self._on_output,
        )

    # 오디오 스트림 시작 전에 현재 asyncio 루프를 저장합니다.
    # input callback은 별도 스레드에서 실행되므로 큐 전달에 이 루프가 필요합니다.
    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._input_stream.start()
        self._output_stream.start()

    async def stop(self) -> None:
        self._input_stream.stop()
        self._output_stream.stop()
        self._input_stream.close()
        self._output_stream.close()

    async def read_input_chunk(self) -> AudioChunk:
        return await self._input_queue.get()

    # Realtime API에서 받은 PCM16 바이트를 재생 버퍼 뒤에 붙입니다.
    def queue_output_audio(self, pcm16: bytes, *, playback_tag=None) -> float:
        if not pcm16:
            return 0.0

        if self._output_sample_rate != self.format.sample_rate:
            pcm16, self._output_resample_state = audioop.ratecv(
                pcm16,
                2,
                self.format.channels,
                self.format.sample_rate,
                self._output_sample_rate,
                self._output_resample_state,
            )

        with self._playback_lock:
            self._playback_buffer.extend(pcm16)
            if pcm16:
                self._playback_spans.append((len(pcm16), playback_tag))

        bytes_per_second = self._output_sample_rate * self.format.channels * 2
        return len(pcm16) / bytes_per_second

    # 사용자가 다시 말하기 시작하면 아직 재생하지 않은 출력 오디오는 버립니다.
    def clear_output_audio(self) -> None:
        with self._playback_lock:
            self._playback_buffer.clear()
            self._playback_spans.clear()
        self._output_resample_state = None

    def get_buffered_output_duration(self) -> float:
        with self._playback_lock:
            buffered_bytes = len(self._playback_buffer)

        bytes_per_second = self._output_sample_rate * self.format.channels * 2
        return buffered_bytes / bytes_per_second

    def get_played_output_duration_ms(self) -> int:
        bytes_per_second = self._output_sample_rate * self.format.channels * 2
        if bytes_per_second <= 0:
            return 0
        return int((self._played_output_bytes / bytes_per_second) * 1000)

    def reset_output_tracking(self) -> None:
        self._played_output_bytes = 0
        self._output_resample_state = None

    def set_status_callback(self, callback: Callable[[str], None]) -> None:
        self._status_callback = callback

    def set_playback_callback(self, callback) -> None:
        self._playback_callback = callback

    def has_pending_playback_callback(self) -> bool:
        with self._playback_lock:
            return self._pending_playback_callbacks > 0

    def get_output_drain_remaining(self) -> float:
        """Time until the last nonzero device block is scheduled to finish.

        This is PortAudio timing, not an acoustic measurement. Clearing queued
        audio doesn't retract a block already handed to the output device.
        """
        with self._playback_lock:
            return max(0.0, self._output_drain_until - time.monotonic())

    def _report_playback(self, callback, tag, at) -> None:
        try:
            callback(tag, at)
        finally:
            with self._playback_lock:
                self._pending_playback_callbacks -= 1

    def _on_input(self, indata: bytes, frames: int, time_info: object, status: sd.CallbackFlags) -> None:
        if status:
            self._notify_status(f"입력 오디오 상태: {status}")

        if self._loop is None:
            return

        pcm16 = bytes(indata)
        if self._input_sample_rate != self.format.sample_rate:
            pcm16, self._input_resample_state = audioop.ratecv(
                pcm16,
                2,
                self.format.channels,
                self._input_sample_rate,
                self.format.sample_rate,
                self._input_resample_state,
            )

        chunk = AudioChunk(
            pcm16=pcm16,
            captured_at=time.time(),
        )

        def put_chunk() -> None:
            try:
                self._input_queue.put_nowait(chunk)
            except asyncio.QueueFull:
                self._notify_status("입력 오디오 큐가 가득 차서 청크를 버렸습니다.")

        self._loop.call_soon_threadsafe(put_chunk)

    def _on_output(self, outdata: bytearray, frames: int, time_info: object, status: sd.CallbackFlags) -> None:
        if status:
            self._notify_status(f"출력 오디오 상태: {status}")

        required_bytes = len(outdata)
        chunk = bytes(required_bytes)
        audible_tags = set()
        callback = self._playback_callback if self._loop is not None else None

        with self._playback_lock:
            if self._playback_buffer:
                take = min(required_bytes, len(self._playback_buffer))
                chunk = bytes(self._playback_buffer[:take]) + bytes(required_bytes - take)
                del self._playback_buffer[:take]
                self._played_output_bytes += take
                offset = 0
                while offset < take and self._playback_spans:
                    length, tag = self._playback_spans.popleft()
                    used = min(length, take-offset)
                    # Only nonzero PCM actually copied to this device block counts.
                    if tag is not None and any(chunk[offset:offset+used]):
                        audible_tags.add(tag)
                    offset += used
                    if used < length:
                        self._playback_spans.appendleft((length-used, tag))
            if callback is not None:
                self._pending_playback_callbacks += len(audible_tags)
            if any(chunk):
                delay = 0.0
                try:
                    estimate = float(time_info.outputBufferDacTime) - float(time_info.currentTime)
                    if math.isfinite(estimate):
                        delay = max(0.0, estimate)
                except (AttributeError, TypeError, ValueError):
                    pass
                until = time.monotonic() + delay + frames / self._output_sample_rate
                self._output_drain_until = max(getattr(self, '_output_drain_until', 0.0), until)

        outdata[:] = chunk
        handed_at = time.monotonic()
        if callback is not None:
            for tag in audible_tags:
                self._loop.call_soon_threadsafe(self._report_playback, callback, tag, handed_at)

    def _notify_status(self, message: str) -> None:
        if self._status_callback is not None:
            self._status_callback(message)


def choose_stream_settings(
    kind: str,
    requested_device: int | str | None,
    requested_sample_rate: int,
    channels: int,
) -> tuple[int, int | str | None]:
    candidate_rates = [requested_sample_rate, 48000, 44100, 32000, 24000, 22050, 16000]
    unique_rates: list[int] = []

    for rate in candidate_rates:
        if rate not in unique_rates:
            unique_rates.append(rate)

    checker = sd.check_input_settings if kind == "input" else sd.check_output_settings

    for rate in unique_rates:
        candidate = resolve_compatible_device(
            requested_device,
            kind,  # type: ignore[arg-type]
            samplerate=rate,
            channels=channels,
        )
        try:
            checker(
                device=candidate,
                channels=channels,
                dtype="int16",
                samplerate=rate,
            )
            return rate, candidate
        except Exception:
            continue

    return requested_sample_rate, resolve_compatible_device(
        requested_device,
        kind,  # type: ignore[arg-type]
        samplerate=requested_sample_rate,
        channels=channels,
    )
