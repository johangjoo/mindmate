from dataclasses import dataclass
from typing import Callable, Protocol


# 실제 마이크/스피커 구현체가 따라야 하는 공통 오디오 포맷 정보입니다.
@dataclass(slots=True, frozen=True)
class AudioFormat:
    encoding: str
    sample_rate: int
    channels: int


# PCM16 오디오 데이터 한 조각을 표현합니다.
@dataclass(slots=True, frozen=True)
class AudioChunk:
    pcm16: bytes
    captured_at: float


# 마이크 입력 계층의 공통 인터페이스입니다.
# 운영체제별 구현이 달라도 이 규약만 맞추면 상위 로직은 그대로 재사용할 수 있습니다.
class AudioInput(Protocol):
    format: AudioFormat

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    def on_chunk(self, listener: Callable[[AudioChunk], None]) -> None: ...


# 스피커 출력 계층의 공통 인터페이스입니다.
# Realtime API에서 받은 오디오를 실제 장치에 재생하는 구현을 이 아래에 숨기게 됩니다.
class AudioOutput(Protocol):
    format: AudioFormat

    async def play(self, chunk: AudioChunk) -> None: ...

    async def flush(self) -> None: ...
