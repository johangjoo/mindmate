from __future__ import annotations

import asyncio
import audioop
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import ExitStack

import sounddevice as sd

try:
    from audio.contracts import AudioChunk, AudioFormat
    from audio.device_resolver import resolve_compatible_device
except ModuleNotFoundError:
    from src.audio.contracts import AudioChunk, AudioFormat
    from src.audio.device_resolver import resolve_compatible_device


_INPUT_HISTORY_SECONDS = 6


def _device_delay(time_info: object, stream, *, capture: bool) -> float:
    """PortAudio timestamps share the stream clock, not the system clock."""
    current = getattr(time_info, "currentTime", None)
    stamp = getattr(time_info, "inputBufferAdcTime" if capture else "outputBufferDacTime", None)
    if isinstance(current, (float, int)) and isinstance(stamp, (float, int)) and stamp > 0:
        delay = current - stamp if capture else stamp - current
        if 0 < delay <= 2:
            return delay
    # Some host APIs leave the ADC/DAC timestamp zero or repeat currentTime.
    latency = getattr(stream, "latency", 0)
    return latency if isinstance(latency, (float, int)) and 0 < latency <= 2 else 0.0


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
        self._input_started = self._output_started = self._closed = False
        max_chunks = max(1, _INPUT_HISTORY_SECONDS * self._input_sample_rate // self._input_chunk_frames)
        self._input_queue: asyncio.Queue[AudioChunk] = asyncio.Queue(maxsize=max_chunks)
        self._playback_buffer = bytearray()
        self._playback_lock = threading.Lock()
        self._status_callback: Callable[[str], None] | None = None
        self._input_resample_state: tuple[bytes, int] | None = None
        self._output_resample_state: tuple[bytes, int] | None = None
        self._output_bytes_per_second = self._output_sample_rate * channels * 2
        # Scheduled blocks store their first DAC sample time and real PCM byte
        # count. Silence padding at the end of a block is not assistant speech.
        self._scheduled: deque[tuple[float, int]] = deque()
        self._next_dac_at = 0.0
        self._submitted_bytes = self._tracking_start = 0
        self._queued_bytes = self._sent_bytes = self._discarded_bytes = 0
        self._output_underflows = 0

        self._input_stream = sd.RawInputStream(
            samplerate=self._input_sample_rate,
            channels=channels,
            dtype="int16",
            blocksize=self._input_chunk_frames,
            device=resolved_input_device,
            callback=self._on_input,
        )
        try:
            self._output_stream = sd.RawOutputStream(
                samplerate=self._output_sample_rate,
                channels=channels,
                dtype="int16",
                blocksize=self._output_chunk_frames,
                device=resolved_output_device,
                callback=self._on_output,
            )
        except BaseException:
            self._input_stream.close()
            raise

    async def start_input(self) -> None:
        """Begin bounded, in-memory capture while a user-started session connects."""
        if self._closed:
            raise RuntimeError("Audio streams already closed")
        if self._input_started:
            return
        self._loop = asyncio.get_running_loop()
        try:
            self._input_stream.start()
            self._input_started = True
        except BaseException:
            await self.stop()
            raise

    async def start(self) -> None:
        await self.start_input()
        if not self._output_started:
            try:
                self._output_stream.start()
                self._output_started = True
            except BaseException:
                await self.stop()
                raise

    async def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._loop = None
        try:
            with ExitStack() as cleanup:
                cleanup.callback(self._output_stream.close)
                cleanup.callback(self._input_stream.close)
                if self._output_started:
                    cleanup.callback(self._output_stream.stop)
                if self._input_started:
                    cleanup.callback(self._input_stream.stop)
        finally:
            while not self._input_queue.empty():
                self._input_queue.get_nowait()
            self._input_resample_state = None
            self.clear_output_audio()

    async def read_input_chunk(self) -> AudioChunk:
        while True:
            chunk = await self._input_queue.get()
            if time.time() - chunk.captured_at < _INPUT_HISTORY_SECONDS:
                return chunk

    # Realtime API에서 받은 PCM16 바이트를 재생 버퍼 뒤에 붙입니다.
    def queue_output_audio(self, pcm16: bytes) -> float:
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
            self._queued_bytes += len(pcm16)

        return len(pcm16) / self._output_bytes_per_second

    def output_counts(self) -> dict[str, int]:
        """Lifetime output frames. Sent means handed to PortAudio, not necessarily heard."""
        frame_bytes = self.format.channels * 2
        with self._playback_lock:
            return {
                "queued": self._queued_bytes // frame_bytes,
                "sent": self._sent_bytes // frame_bytes,
                "discarded": self._discarded_bytes // frame_bytes,
                "underflows": self._output_underflows,
                "rate": self._output_sample_rate,
            }

    # 사용자가 다시 말하기 시작하면 아직 재생하지 않은 출력 오디오는 버립니다.
    def clear_output_audio(self) -> None:
        with self._playback_lock:
            self._discarded_bytes += len(self._playback_buffer)
            self._playback_buffer.clear()
            # Explicit interruption must not wait for or credit late audio.
            self._submitted_bytes = self._played_bytes(time.monotonic())
            self._tracking_start = 0
            self._scheduled.clear()
        self._output_resample_state = None

    def get_buffered_output_duration(self) -> float:
        with self._playback_lock:
            now = time.monotonic()
            if self._playback_buffer:
                lead = self._next_dac_at - now
                if lead <= 0:
                    lead = _device_delay(None, self._output_stream, capture=False)
                return lead + len(self._playback_buffer) / self._output_bytes_per_second
            if self._scheduled:
                start, size = self._scheduled[-1]
                return max(0.0, start + size / self._output_bytes_per_second - now)
            return 0.0

    def _played_bytes(self, now: float) -> int:
        # Called under the playback lock. Do not count submitted samples that
        # have not reached the DAC, including partially rendered callbacks.
        rate = self._output_bytes_per_second
        pending = sum(min(size, max(0.0, start + size / rate - now) * rate)
                      for start, size in self._scheduled)
        return max(0, self._submitted_bytes - self._tracking_start - round(pending))

    def get_played_output_duration_ms(self) -> int:
        with self._playback_lock:
            return int(1000 * self._played_bytes(time.monotonic()) / self._output_bytes_per_second)

    def reset_output_tracking(self) -> None:
        with self._playback_lock:
            self._tracking_start = self._submitted_bytes + len(self._playback_buffer)
        self._output_resample_state = None

    def set_status_callback(self, callback: Callable[[str], None]) -> None:
        self._status_callback = callback

    def _on_input(self, indata: bytes, frames: int, time_info: object, status: sd.CallbackFlags) -> None:
        now = time.time()
        if status:
            self._notify_status(f"입력 오디오 상태: {status}")

        loop = self._loop
        if loop is None:
            return

        # ADC time marks the first sample. Keep the end of the chunk as the
        # cutoff so that the first syllable overlapping a gate is preserved.
        delay = _device_delay(time_info, self._input_stream, capture=True)
        captured_at = now - max(0.0, delay - frames / self._input_sample_rate)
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

        chunk = AudioChunk(pcm16=pcm16, captured_at=captured_at)

        def put_chunk() -> None:
            if self._loop is not loop:
                return
            if self._input_queue.full():
                self._input_queue.get_nowait()
            self._input_queue.put_nowait(chunk)

        loop.call_soon_threadsafe(put_chunk)

    def _on_output(self, outdata: bytearray, frames: int, time_info: object, status: sd.CallbackFlags) -> None:
        now = time.monotonic()
        if status:
            self._notify_status(f"출력 오디오 상태: {status}")

        dac_at = now + _device_delay(time_info, self._output_stream, capture=False)
        required_bytes = len(outdata)
        chunk = bytes(required_bytes)

        with self._playback_lock:
            if status and getattr(status, "output_underflow", False):
                self._output_underflows += 1
            rate = self._output_bytes_per_second
            while self._scheduled and self._scheduled[0][0] + self._scheduled[0][1] / rate <= now:
                self._scheduled.popleft()
            if self._scheduled:
                start, size = self._scheduled[-1]
                dac_at = max(dac_at, start + size / rate)
            self._next_dac_at = dac_at + frames / self._output_sample_rate
            if self._playback_buffer:
                take = min(required_bytes, len(self._playback_buffer))
                chunk = bytes(self._playback_buffer[:take]) + bytes(required_bytes - take)
                del self._playback_buffer[:take]
                self._scheduled.append((dac_at, take))
                self._submitted_bytes += take
                self._sent_bytes += take

        outdata[:] = chunk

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
