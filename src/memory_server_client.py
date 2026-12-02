"""메모리 서버(FastAPI)와 통신하는 클라이언트.

MINDMATE_USER_ID에 설정된 user_id를 그대로 API에 사용한다.
(서버 DB의 user_id 필드와 동일한 값을 .env에 넣으면 된다.)
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from uuid import UUID, uuid4


class MemoryContextUnavailable(RuntimeError):
    """Starting without this context could silently lose pending conversation."""


class MemoryServerHTTPError(RuntimeError):
    """HTTP failure with structured details, while preserving RuntimeError callers."""

    def __init__(self, status_code: int, detail: object = None):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Memory server request failed: {status_code}")


def validate_task_processing(value: object) -> dict[str, object] | None:
    """Keep only a well-formed task phase receipt; it is not a session receipt."""
    if not isinstance(value, dict) or value.get("status") not in ("done", "busy", "remaining"):
        return None
    remaining = value.get("remaining")
    processed = value.get("processed")
    if type(remaining) is not int or remaining < 0 or not isinstance(processed, list):
        return None
    if (value["status"] == "done" and remaining != 0) or (value["status"] == "remaining" and remaining == 0):
        return None
    count_keys = ("created", "updated", "cancelled", "completed", "duplicates", "stale")

    def counts(raw):
        if not isinstance(raw, dict) or any(type(raw.get(k)) is not int or raw[k] < 0 for k in count_keys):
            return None
        return {k: raw[k] for k in count_keys}

    rows = []
    seen = set()
    for row in processed:
        if not isinstance(row, dict) or row.get("status") != "done" or row.get("processed") is not True:
            return None
        try:
            session_id = row["session_id"]
            UUID(session_id)
        except (KeyError, ValueError, TypeError, AttributeError):
            return None
        result = counts(row.get("result"))
        if result is None or session_id in seen:
            return None
        seen.add(session_id)
        rows.append({"status": "done", "processed": True, "session_id": session_id, "result": result})
    receipt = {"status": value["status"], "remaining": remaining, "processed": rows}
    if "counts" in value:
        total = counts(value["counts"])
        if total is None or any(total[k] != sum(row["result"][k] for row in rows) for k in count_keys):
            return None
        receipt["counts"] = total
    return receipt


class MemoryProcessingError(RuntimeError):
    """Raw upload was acknowledged, but the later task/P5 request did not finish."""

    def __init__(self, session_id: str, cause: Exception):
        self.raw_saved = True
        self.session_id = session_id
        self.status_code = cause.status_code if isinstance(cause, MemoryServerHTTPError) else None
        detail = cause.detail if isinstance(cause, MemoryServerHTTPError) else None
        self.processing_detail = detail if isinstance(detail, dict) else None
        self.task_processing = validate_task_processing(detail.get("task_processing")) if isinstance(detail, dict) else None
        super().__init__("대화 원문 저장 완료 · 일정·기억 처리 상태 확인 필요")


def _raise_http_error(exc: HTTPError) -> None:
    detail = exc.read().decode("utf-8", errors="replace")
    try:
        data = json.loads(detail).get("detail", {})
        code = data.get("code") if isinstance(data, dict) else data
    except (ValueError, AttributeError):
        data = None
        code = None
    if code in ("memory_context_too_large", "memory_snapshot_retry", "memory_queue_unavailable"):
        message = ("미정리 대화가 입력 한도를 넘었습니다. 기억을 정리한 뒤 다시 시작해 주세요."
                   if code == 'memory_context_too_large'
                   else "기억 상태를 읽지 못했습니다. 서버 준비 상태를 확인하고 다시 시작해 주세요.")
        raise MemoryContextUnavailable(message) from exc
    raise MemoryServerHTTPError(exc.code, data) from exc


@dataclass(slots=True, frozen=True)
class MemoryServerClient:
    base_url: str
    user_id: str
    api_key: str = ""
    character_id: str = "study"
    timeout_seconds: int = 10
    extraction_timeout_seconds: int = 900
    outbox_directory: str | Path | None = None

    def _user_url(self) -> str:
        return f"{self.base_url.rstrip('/')}/users/{quote(self.user_id, safe='')}"

    def _outbox(self) -> Path:
        root = self.outbox_directory or os.getenv("MINDMATE_MEMORY_OUTBOX_DIR")
        if root is None:
            state = os.getenv("LOCALAPPDATA") or os.getenv("XDG_STATE_HOME")
            root = (Path(state) if state else Path.home() / ".local" / "state") / "MindMate" / "memory-outbox"
        identity = hashlib.sha256((self.base_url.rstrip('/') + "\n" + self.user_id).encode()).hexdigest()
        return Path(root) / identity

    def _persist_upload(self, payload: dict[str, object]) -> Path:
        directory = self._outbox()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{payload['client_session_id']}.json"
        temporary = path.with_suffix(f".{uuid4().hex}.tmp")
        try:
            with temporary.open("w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        return path

    def _upload(self, path: Path, payload: dict[str, object]) -> dict[str, object]:
        result = self._post_json(f"{self._user_url()}/sessions", payload)
        try:
            same_id = UUID(str(result.get("session_id"))) == UUID(str(payload["client_session_id"]))
        except (ValueError, TypeError, AttributeError):
            same_id = False
        queue = result.get("memory_queue")
        if not same_id or not isinstance(queue, dict) or queue.get("enqueued") is not payload["enqueue_memory"]:
            raise RuntimeError("Memory server did not acknowledge the session ID and queue mode. Update the server before retrying.")
        # Acknowledgement means raw + queue are durable. Consolidation can fail separately.
        path.unlink(missing_ok=True)
        return result

    def _recover_uploads(self, *, exclude: Path | None = None, limit: int = 5) -> None:
        """Replay only raw uploads, never LLM requests. UUID/date/mode remain unchanged."""
        ordered = []
        for path in self._outbox().glob("*.json"):
            if path == exclude:
                continue
            try:
                ordered.append((path.stat().st_mtime_ns, path.name, path))
            except FileNotFoundError:
                continue
        # UUID lexical order is random; preserve completed-session upload order on recovery.
        paths = [entry[2] for entry in sorted(ordered)]
        for path in paths[:limit]:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                required = {"client_session_id", "session_date", "character_id", "turns", "enqueue_memory"}
                if not isinstance(payload, dict) or set(payload) != required:
                    raise ValueError("Invalid memory upload record.")
                if str(UUID(str(payload["client_session_id"]))) != path.stem:
                    raise ValueError("Invalid memory upload ID.")
                if not isinstance(payload["enqueue_memory"], bool):
                    raise ValueError("Invalid memory upload mode.")
                self._upload(path, payload)
            except FileNotFoundError:
                continue  # Another caller already received an acknowledgement.
            except (OSError, RuntimeError, ValueError, TypeError) as exc:
                raise MemoryContextUnavailable("대화 원문 업로드 대기 중. 연결을 확인한 뒤 다시 시작해 주세요.") from exc
        if len(paths) > limit:
            raise MemoryContextUnavailable("대화 원문 복구 중. 다시 시작하면 남은 원문을 이어서 업로드합니다.")

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.user_id and self.api_key)

    async def verify(self) -> bool:
        """서버에 user_id가 실제로 존재하는지 확인한다."""
        if not self.enabled:
            return False
        try:
            await asyncio.to_thread(
                self._get_json,
                self._user_url(),
            )
            return True
        except RuntimeError:
            return False

    async def get_memory_pack(
        self,
        character_id: str | None = None,
        *,
        shared_limit: int = 0,
        private_limit: int = 0,
        reflection_limit: int = 0,
        max_prompt_chars: int = 12000,
    ) -> dict[str, object] | None:
        """Fetch the user's common pack; character_id is source compatibility only."""
        if not self.enabled:
            return None
        try:
            await asyncio.to_thread(self._recover_uploads)
            params = urlencode({
                "shared_limit": shared_limit,
                "private_limit": private_limit,
                "reflection_limit": reflection_limit,
                "max_prompt_chars": max_prompt_chars,
            })
            return await asyncio.to_thread(
                self._get_json,
                (
                    f"{self._user_url()}/memory-pack?{params}"
                ),
            )
        except MemoryContextUnavailable:
            raise
        except Exception as exc:
            # With P5 the unavailable pack may contain the only copy sent to this
            # conversation of recent unprocessed sessions. Never silently omit it.
            raise MemoryContextUnavailable("기억을 불러오지 못했습니다. 서버 연결을 확인하고 다시 시작해 주세요.") from exc

    async def save_session(
        self,
        transcript: str | list[dict[str, str]],
        *,
        character_id: str | None = None,
        extract: bool = False,
        force: bool = False,
        session_date: str | None = None,
    ) -> dict[str, object] | None:
        """Store raw dialogue; extract=True processes tasks before checking P5."""
        if not self.enabled:
            return None
        turns = normalize_turns(transcript)
        if not turns:
            return None
        eligible = extract and any(turn['role'] == 'user' for turn in turns)
        payload = {
            "client_session_id": str(uuid4()),
            "session_date": session_date or datetime.now().date().isoformat(),
            "character_id": character_id or self.character_id,
            "turns": turns,
            "enqueue_memory": eligible,
        }
        path = await asyncio.to_thread(self._persist_upload, payload)
        await asyncio.to_thread(self._recover_uploads, exclude=path)
        session = await asyncio.to_thread(self._upload, path, payload)
        if eligible:
            try:
                session["extract_result"] = await self.flush_pending(character_id, force=force)
            except Exception as exc:
                # Never requeue an acknowledged raw upload or retry a paid flush.
                raise MemoryProcessingError(str(session["session_id"]), exc) from exc
        return session

    async def get_pending_status(self) -> dict[str, object] | None:
        """Read P5 status without upload recovery, model calls, or flush retries."""
        if not self.enabled:
            return None
        return await asyncio.to_thread(self._get_json, f"{self._user_url()}/memory-pending/status")

    async def get_task_processing_status(self, session_id: str | None = None) -> dict[str, object] | None:
        """Read global status, optionally with proof for one acknowledged session."""
        if not self.enabled:
            return None
        url = f"{self._user_url()}/task-processing/status"
        if session_id is not None:
            UUID(session_id)
            # Server-generated legacy IDs use 32 hex characters and the DB
            # looks up the original string, not a canonicalized UUID value.
            url += "?" + urlencode({"session_id": session_id})
        return await asyncio.to_thread(self._get_json, url)

    async def flush_pending(self, character_id: str | None = None, *, force: bool = False) -> dict[str, object] | None:
        """Process pending schedules first, then P5 (force=True includes a short group)."""
        if not self.enabled:
            return None
        return await asyncio.to_thread(
            self._post_json,
            f"{self._user_url()}/memory-pending/flush",
            {"force": force},
            timeout_seconds=self.extraction_timeout_seconds,
        )

    async def get_context(
        self,
        interaction_limit: int | None = None,
        diary_limit: int | None = None,
        task_limit: int | None = None,
        emotion_limit: int | None = None,
    ) -> dict[str, object] | None:
        """사용자 프로필과 최근 기록을 한 번에 가져온다.

        limit 인자를 비워두면 user_id 필터에 매칭되는 모든 문서를 받아온다.
        """
        _ = (interaction_limit, diary_limit, task_limit, emotion_limit)
        return await self.get_memory_pack()

    async def request_organize_now(
        self,
        transcript: str,
        interaction_date: str,
    ) -> dict[str, object] | None:
        """세션 종료 시 서버에 organize 분석을 즉시 실행하라고 요청한다.

        서버의 추출·갱신이 끝날 때까지 기다린다. 원문은 정리 요청 전에 별도 저장된다.
        """
        if not normalize_turns(transcript):
            return await self.flush_pending(force=True)
        return await self.save_session(transcript, extract=True, force=True, session_date=interaction_date)

    async def ingest_text(self, raw_text: str) -> dict[str, object] | None:
        """사용자 발화 원문을 날짜별 interactions에 누적 저장한다."""
        return await self.save_session(raw_text, extract=False)

    def _get_json(self, url: str) -> dict[str, object]:
        request = Request(
            url=url,
            headers={
                "Accept": "application/json",
                "User-Agent": "MindmateRaspberryPi/1.0",
                "X-API-Key": self.api_key,
            },
            method="GET",
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                body = response.read().decode("utf-8")
        except HTTPError as exc:
            _raise_http_error(exc)
        except URLError as exc:
            raise RuntimeError(f"Memory server request failed: {exc}") from exc

        result = json.loads(body)
        if not isinstance(result, dict):
            raise RuntimeError("Memory server returned a non-object JSON response.")
        return result

    def _post_json(self, url: str, payload: dict[str, object], *,
                   timeout_seconds: int | None = None) -> dict[str, object]:
        data = json.dumps(payload).encode("utf-8")
        request = Request(
            url=url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "MindmateRaspberryPi/1.0",
                "X-API-Key": self.api_key,
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds if timeout_seconds is None else timeout_seconds) as response:
                body = response.read().decode("utf-8")
        except HTTPError as exc:
            _raise_http_error(exc)
        except URLError as exc:
            raise RuntimeError(f"Memory server request failed: {exc}") from exc

        result = json.loads(body)
        if not isinstance(result, dict):
            raise RuntimeError("Memory server returned a non-object JSON response.")
        return result


def normalize_turns(transcript: str | list[dict[str, str]]) -> list[dict[str, str]]:
    if isinstance(transcript, str):
        text = transcript.strip()
        return [{"role": "user", "text": text}] if text else []

    turns: list[dict[str, str]] = []
    for turn in transcript:
        role = str(turn.get("role") or "").strip()
        text = str(turn.get("text") or "").strip()
        if role not in {"user", "assistant"} or not text:
            continue
        turns.append({"role": role, "text": text})
    return turns
