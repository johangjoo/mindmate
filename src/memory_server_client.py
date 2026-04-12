from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

_OBJECT_ID_RE = re.compile(r"^[0-9a-fA-F]{24}$")


@dataclass(slots=True, frozen=True)
class MemoryServerClient:
    base_url: str
    user_id: str
    timeout_seconds: int = 10

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.user_id)

    async def resolve(self) -> "MemoryServerClient":
        """.env의 MINDMATE_USER_ID가 username이면 실제 ObjectId로 변환한 새 클라이언트를 반환한다.

        - 이미 24자리 hex ObjectId면 그대로 사용
        - 아니면 GET /users 에서 user_name 으로 검색해 user_id 획득
        - 서버에 해당 유저가 없으면 RuntimeError
        """
        if not self.enabled:
            return self

        raw = self.user_id.strip()

        # 이미 ObjectId 형식이면 서버에서 직접 확인
        if _OBJECT_ID_RE.match(raw):
            return self

        # username으로 검색
        resolved_id = await asyncio.to_thread(self._find_user_id_by_name, raw)
        return MemoryServerClient(
            base_url=self.base_url,
            user_id=resolved_id,
            timeout_seconds=self.timeout_seconds,
        )

    def _find_user_id_by_name(self, user_name: str) -> str:
        """GET /users 로 전체 목록을 가져와 user_name이 일치하는 user_id를 반환한다."""
        request = Request(
            url=f"{self.base_url}/users",
            headers={"Accept": "application/json", "User-Agent": "MindmateRaspberryPi/1.0"},
            method="GET",
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                users = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError) as exc:
            raise RuntimeError(f"사용자 목록 조회 실패: {exc}") from exc

        if not isinstance(users, list):
            raise RuntimeError("GET /users 응답 형식이 올바르지 않습니다.")

        for user in users:
            if user.get("user_name") == user_name:
                uid = str(user.get("user_id", "")).strip()
                if uid:
                    return uid

        raise RuntimeError(
            f"user_name='{user_name}' 인 사용자를 서버에서 찾을 수 없습니다. "
            f"먼저 POST /users 로 프로필을 생성해 주세요."
        )

    async def get_context(
        self,
        interaction_limit: int = 5,
        diary_limit: int = 3,
        task_limit: int = 5,
    ) -> dict[str, object] | None:
        """사용자 프로필과 최근 기록을 한 번에 가져온다."""
        if not self.enabled:
            return None
        return await asyncio.to_thread(
            self._get_json,
            f"{self.base_url}/users/{self.user_id}/context"
            f"?interaction_limit={interaction_limit}"
            f"&diary_limit={diary_limit}"
            f"&task_limit={task_limit}",
        )

    async def ingest_text(self, raw_text: str) -> dict[str, object] | None:
        if not self.enabled:
            return None

        payload = {
            "interaction_date": datetime.now().date().isoformat(),
            "raw_text": raw_text,
        }
        return await asyncio.to_thread(
            self._post_json,
            f"{self.base_url}/users/{self.user_id}/ingest-text",
            payload,
        )

    def _get_json(self, url: str) -> dict[str, object]:
        request = Request(
            url=url,
            headers={
                "Accept": "application/json",
                "User-Agent": "MindmateRaspberryPi/1.0",
            },
            method="GET",
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                body = response.read().decode("utf-8")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Memory server request failed: {exc.code} {detail}") from exc
        except URLError as exc:
            raise RuntimeError(f"Memory server request failed: {exc}") from exc

        result = json.loads(body)
        if not isinstance(result, dict):
            raise RuntimeError("Memory server returned a non-object JSON response.")
        return result

    def _post_json(self, url: str, payload: dict[str, object]) -> dict[str, object]:
        data = json.dumps(payload).encode("utf-8")
        request = Request(
            url=url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "MindmateRaspberryPi/1.0",
            },
            method="POST",
        )

        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                body = response.read().decode("utf-8")
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Memory server request failed: {exc.code} {detail}") from exc
        except URLError as exc:
            raise RuntimeError(f"Memory server request failed: {exc}") from exc

        result = json.loads(body)
        if not isinstance(result, dict):
            raise RuntimeError("Memory server returned a non-object JSON response.")
        return result
