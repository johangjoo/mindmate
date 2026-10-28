"""출력 접수와 실제 전달 성공을 구분하는 Adapter. 기존 음성 코드는 수정하지 않는다."""

from typing import Any, Callable, Protocol

from .models import DeliveryReceipt, DeliveryStatus, InterventionMessage


class InterventionOutput(Protocol):
    def deliver(self, message: InterventionMessage) -> DeliveryReceipt: ...


class MockOutputAdapter:
    """합성 데모/테스트의 전달 결과. DELIVERED도 실제 음성 재생을 의미하지 않는다."""

    def __init__(self, receipt: DeliveryReceipt | None = None) -> None:
        self.receipt = receipt or DeliveryReceipt(DeliveryStatus.DELIVERED, "Mock 전달 성공")
        self.messages: list[InterventionMessage] = []

    def deliver(self, message: InterventionMessage) -> DeliveryReceipt:
        self.messages.append(message)
        return self.receipt


class CallbackOutputAdapter:
    """호스트의 출력 함수는 결과를 명시적으로 보고해야 한다."""

    def __init__(self, callback: Callable[[InterventionMessage], DeliveryReceipt]) -> None:
        self.callback = callback

    def deliver(self, message: InterventionMessage) -> DeliveryReceipt:
        return self.callback(message)


class RealtimeOutputAdapter:
    """기존 send_event를 주입받아 Realtime 응답을 요청한다.

    is_ready는 연결/세션 준비/기존 응답 재생 상태를 확인하는 호스트 콜백이다.
    send_event가 None을 반환하므로 요청 후에도 실제 스피커 재생을 확정하지 않는다.
    재생 완료 확인 시 호스트가 agent.confirm_delivery(decision_id)를 호출해야 한다.
    """

    def __init__(self, send_event: Callable[[dict[str, Any]], None], is_ready: Callable[[], bool]) -> None:
        self.send_event, self.is_ready = send_event, is_ready

    def deliver(self, message: InterventionMessage) -> DeliveryReceipt:
        if not self.is_ready():
            return DeliveryReceipt(DeliveryStatus.FAILED, "Realtime 세션이 준비되지 않았거나 응답 중입니다.")
        # 기존 대화/도구가 허용 질문에 섞이지 않도록 별도 응답 맥락을 사용한다.
        # response.created.metadata로 실제 응답 ID와 출력 ID를 연결할 수 있다.
        self.send_event({"type": "response.create", "event_id": message.output_id, "response": {
            "conversation": "none", "input": [], "output_modalities": ["audio"],
            "tools": [], "tool_choice": "none",
            "metadata": {"proactive_output_id": message.output_id,
                         "proactive_probe_id": message.probe_id or "", "proactive_kind": message.kind.value},
            "instructions": f"다음 문장만 한국어로 읽으세요. 설명이나 답변을 덧붙이지 마세요: {message.content}"}})
        return DeliveryReceipt(DeliveryStatus.ACCEPTED, "응답 요청 접수. 실제 재생 완료 ACK 필요")
