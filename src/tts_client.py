from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


@dataclass(slots=True, frozen=True)
class CosyVoiceTTSClient:
    base_url: str
    expected_sample_rate: int = 24000
    timeout_seconds: float = 120.0

    async def verify(self) -> dict[str, object]:
        return await asyncio.to_thread(self._get_health)

    async def stream_pcm(self, text: str, character_id: str = "study") -> AsyncIterator[bytes]:
        payload = json.dumps(
            {"text": text, "character_id": character_id},
            ensure_ascii=False,
        ).encode("utf-8")
        request = Request(
            url=f"{self.base_url}/v1/tts",
            data=payload,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Accept": "application/octet-stream",
                "User-Agent": "MindmateTTSClient/1.0",
            },
            method="POST",
        )

        try:
            response = await asyncio.to_thread(urlopen, request, timeout=self.timeout_seconds)
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"TTS server request failed: {exc.code} {detail}") from exc
        except URLError as exc:
            raise RuntimeError(f"TTS server connection failed: {exc}") from exc

        try:
            sample_rate = int(response.headers.get("X-Sample-Rate", "0"))
            if sample_rate != self.expected_sample_rate:
                raise RuntimeError(
                    f"TTS sample rate mismatch: expected {self.expected_sample_rate}, got {sample_rate}"
                )

            while True:
                chunk = await asyncio.to_thread(response.read, 8192)
                if not chunk:
                    break
                yield chunk
        finally:
            response.close()

    def _get_health(self) -> dict[str, object]:
        request = Request(
            url=f"{self.base_url}/health",
            headers={"Accept": "application/json", "User-Agent": "MindmateTTSClient/1.0"},
            method="GET",
        )
        try:
            with urlopen(request, timeout=min(self.timeout_seconds, 10.0)) as response:
                result = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError) as exc:
            raise RuntimeError(
                f"CosyVoice TTS server is not ready at {self.base_url}: {exc}"
            ) from exc
        if not isinstance(result, dict) or result.get("status") != "ready":
            raise RuntimeError(f"Unexpected TTS health response: {result!r}")
        return result
