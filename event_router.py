"""Realtime API 이벤트를 종류별 핸들러에 연결하는 라우터."""

from __future__ import annotations

from typing import Callable, Dict, List


_IGNORED_EVENT_TYPES = {
    # 정상 동작 중 매우 자주 오지만 별도 처리가 필요 없는 이벤트들이다.
    "conversation.item.added",
    "conversation.item.created",
    "conversation.item.done",
    "response.output_item.added",
    "response.output_item.done",
    "response.content_part.added",
    "response.content_part.done",
    "response.audio.done",
    "response.output_audio.done",
    "response.function_call_arguments.delta",
    "response.function_call_arguments.done",
    "rate_limits.updated",
}


class EventRouter:
    """이벤트 타입과 핸들러 함수를 연결하고 호출 순서를 관리한다."""

    def __init__(self) -> None:
        self._handlers: Dict[str, List[Callable[[dict], None]]] = {}

    def on(self, event_type: str) -> Callable:
        """특정 이벤트 타입에 대한 핸들러를 등록하는 데코레이터를 만든다."""

        def decorator(fn: Callable[[dict], None]) -> Callable:
            self._handlers.setdefault(event_type, []).append(fn)
            return fn

        return decorator

    def route(self, event: dict) -> None:
        """들어온 이벤트를 타입에 맞는 핸들러들에게 전달한다."""
        event_type: str = event.get("type", "unknown")
        handlers = self._handlers.get(event_type)

        if not handlers:
            if event_type not in _IGNORED_EVENT_TYPES:
                print(f"[이벤트] 아직 처리하지 않는 이벤트입니다: {event_type}")
            return

        for handler in handlers:
            try:
                handler(event)
            except Exception as exc:
                print(f"[이벤트] 처리 중 오류가 났습니다 ({event_type} / {handler.__name__}): {exc}")

    def registered_types(self) -> list[str]:
        """현재 등록된 이벤트 타입 목록을 반환한다."""
        return list(self._handlers.keys())


# 프로그램 전체에서 하나의 라우터 인스턴스를 공유한다.
router = EventRouter()

# 다른 모듈에서 간단하게 불러 쓸 수 있도록 별칭을 노출한다.
on = router.on
route = router.route
