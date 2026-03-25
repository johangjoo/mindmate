from __future__ import annotations

"""
Realtime API에서 DB 조회 / 웹 검색 같은 툴을 어떻게 붙이는지 보여주기 위한
"리뷰용 예제 파일"입니다.

중요:
- 이 파일은 현재 앱에 연결되지 않습니다.
- 바로 실행해서 동작시키는 목적보다, 구조를 읽고 코드 리뷰하는 목적에 맞춰 작성했습니다.
- OpenAI Realtime의 tool-calling 흐름을 Python 코드로 풀어쓴 예시입니다.

핵심 개념:
1. 세션 시작 시 `tools` 를 모델에 알려준다.
2. 사용자가 말하면 모델은
   - 바로 대답하거나
   - tool call을 만들 수 있다.
3. 클라이언트/서버 앱이 tool call을 받아 실제 DB / 웹 검색을 수행한다.
4. 결과를 `function_call_output` 으로 다시 대화에 넣는다.
5. 마지막으로 `response.create` 를 보내면 모델이 툴 결과를 바탕으로 최종 답변한다.
"""

import json
from dataclasses import dataclass
from typing import Any


@dataclass(slots=True, frozen=True)
class ToolCall:
    """
    Realtime 서버가 요청한 "함수 호출" 1건을 표현합니다.

    Realtime에서 tool call은 보통:
    - 어떤 함수(name)를
    - 어떤 인자(arguments)로
    - 어떤 call_id에 대해
    실행하라는 의미입니다.
    """

    call_id: str
    name: str
    arguments: dict[str, Any]


class RealtimeToolingExample:
    """
    Realtime + 툴 사용 구조를 설명하기 위한 예제 오케스트레이터입니다.

    실제 앱이라면 이 클래스 바깥에서:
    - WebSocket 연결
    - 마이크 입력
    - 오디오 출력
    - 이벤트 루프
    를 관리하게 됩니다.
    """

    def build_session_update_event(self) -> dict[str, Any]:
        """
        세션 시작 시 모델에게 "이런 툴을 사용할 수 있다"는 사실을 알려주는 이벤트입니다.

        여기서 중요한 건 description 입니다.
        description 안에:
        - 언제 이 툴을 써야 하는지
        - 언제 쓰지 말아야 하는지
        - 어떤 질문에 대응하는지
        를 적어야 모델이 올바르게 판단합니다.
        """

        return {
            "type": "session.update",
            "session": {
                "type": "realtime",
                "instructions": (
                    "당신은 음성 비서입니다. "
                    "내부 프로젝트 정보가 필요하면 query_project_db 툴을 사용하세요. "
                    "최신 웹 정보가 필요하면 web_search 툴을 사용하세요. "
                    "툴이 필요 없는 일반 대화는 바로 답하세요. "
                    "중요한 쓰기 작업은 하지 말고 읽기 작업만 수행하세요."
                ),
                "tools": [
                    {
                        "type": "function",
                        "name": "query_project_db",
                        "description": (
                            "프로젝트 내부 정보, 일정, 메모, 로컬 데이터베이스 내용을 조회할 때 사용합니다. "
                            "최신 인터넷 정보에는 사용하지 않습니다."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "query": {
                                    "type": "string",
                                    "description": "조회할 질의문",
                                },
                                "limit": {
                                    "type": "integer",
                                    "description": "최대 결과 개수",
                                    "default": 5,
                                },
                            },
                            "required": ["query"],
                            "additionalProperties": False,
                        },
                    },
                    {
                        "type": "function",
                        "name": "web_search",
                        "description": (
                            "최신 뉴스, 날씨, 가격, 웹 기반 최신 정보가 필요할 때 사용합니다. "
                            "내부 프로젝트 정보 조회에는 사용하지 않습니다."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "query": {
                                    "type": "string",
                                    "description": "검색 질의문",
                                },
                                "top_k": {
                                    "type": "integer",
                                    "description": "가져올 결과 개수",
                                    "default": 3,
                                },
                            },
                            "required": ["query"],
                            "additionalProperties": False,
                        },
                    },
                ],
            },
        }

    def handle_server_event(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        """
        서버에서 온 Realtime 이벤트를 받아, 필요한 후속 클라이언트 이벤트 목록을 돌려줍니다.

        이 메서드의 역할:
        - 서버가 tool call을 요청했는지 확인
        - 요청했다면 실제 함수를 실행
        - 그 결과를 다시 conversation item으로 만들어 반환
        - 마지막에 response.create까지 만들어 반환

        반환 타입을 list[dict]로 한 이유:
        한 번의 서버 이벤트에 대해
        - function_call_output 1개
        - response.create 1개
        같은 식으로 여러 클라이언트 이벤트를 보낼 수 있기 때문입니다.
        """

        event_type = str(event.get("type", "")).strip()

        # 일반 텍스트/오디오 응답 이벤트는 여기서 처리하지 않습니다.
        # 이 예제 파일의 관심사는 "tool call이 들어왔을 때 어떤 식으로 대응하는가" 입니다.
        if event_type != "response.function_call_arguments.done":
            return []

        tool_call = self.parse_tool_call(event)
        tool_output = self.execute_tool(tool_call)

        return [
            self.build_function_call_output_event(
                call_id=tool_call.call_id,
                output=tool_output,
            ),
            self.build_response_create_event(),
        ]

    def parse_tool_call(self, event: dict[str, Any]) -> ToolCall:
        """
        Realtime 서버 이벤트에서 tool call 내용을 꺼냅니다.

        공식 Realtime 문서 기준으로 function calling은
        - name
        - call_id
        - arguments(JSON 문자열)
        을 기반으로 처리합니다.
        """

        call_id = str(event.get("call_id", "")).strip()
        name = str(event.get("name", "")).strip()
        raw_arguments = str(event.get("arguments", "{}"))

        if not call_id:
            raise RuntimeError(f"tool call에 call_id가 없습니다: {event}")
        if not name:
            raise RuntimeError(f"tool call에 name이 없습니다: {event}")

        try:
            arguments = json.loads(raw_arguments)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"tool call arguments 파싱에 실패했습니다: {raw_arguments}"
            ) from exc

        if not isinstance(arguments, dict):
            raise RuntimeError(
                f"tool call arguments는 object여야 합니다: {arguments!r}"
            )

        return ToolCall(
            call_id=call_id,
            name=name,
            arguments=arguments,
        )

    def execute_tool(self, tool_call: ToolCall) -> str:
        """
        실제 툴 실행부입니다.

        여기서는 예제 목적이므로:
        - DB 조회
        - 웹 검색
        을 각각 간단한 mock 함수로 분리했습니다.

        실제 서비스에서는 이 부분이 다음 중 하나가 됩니다.
        - SQLite 질의
        - PostgreSQL 질의
        - 로컬 JSON/문서 조회
        - 검색 API 호출
        - 자체 크롤러 호출
        """

        if tool_call.name == "query_project_db":
            return self.query_project_db(
                query=str(tool_call.arguments.get("query", "")),
                limit=int(tool_call.arguments.get("limit", 5)),
            )

        if tool_call.name == "web_search":
            return self.web_search(
                query=str(tool_call.arguments.get("query", "")),
                top_k=int(tool_call.arguments.get("top_k", 3)),
            )

        raise RuntimeError(f"지원하지 않는 툴입니다: {tool_call.name}")

    def query_project_db(self, query: str, limit: int) -> str:
        """
        내부 DB 조회 예시입니다.

        실제 구현이라면 여기서:
        - SELECT 쿼리 실행
        - 벡터 검색
        - 메모/일정/문서 조회
        등을 수행합니다.

        중요한 점:
        - 결과를 너무 길게 주지 않습니다.
        - 모델에게 필요한 핵심 정보만 구조화해서 돌려줍니다.
        """

        mock_rows = [
            {"title": "주간 회의", "date": "2026-03-26 14:00"},
            {"title": "라즈베리파이 테스트", "date": "2026-03-27 19:00"},
            {"title": "졸업작품 점검", "date": "2026-03-28 13:00"},
        ]
        selected = mock_rows[: max(1, limit)]

        return json.dumps(
            {
                "tool": "query_project_db",
                "query": query,
                "results": selected,
            },
            ensure_ascii=False,
        )

    def web_search(self, query: str, top_k: int) -> str:
        """
        웹 검색 예시입니다.

        실제 구현이라면 여기서:
        - 검색 API
        - 뉴스/검색 엔진
        - 자체 브라우저 모듈
        을 호출합니다.

        마찬가지로 결과는 길게 넣지 않고, 모델이 답변 생성에 필요한 핵심만 정리해서 돌려줍니다.
        """

        mock_hits = [
            {
                "title": "예시 검색 결과 1",
                "url": "https://example.com/result-1",
                "snippet": "첫 번째 검색 결과 요약",
            },
            {
                "title": "예시 검색 결과 2",
                "url": "https://example.com/result-2",
                "snippet": "두 번째 검색 결과 요약",
            },
            {
                "title": "예시 검색 결과 3",
                "url": "https://example.com/result-3",
                "snippet": "세 번째 검색 결과 요약",
            },
        ]

        return json.dumps(
            {
                "tool": "web_search",
                "query": query,
                "results": mock_hits[: max(1, top_k)],
            },
            ensure_ascii=False,
        )

    def build_function_call_output_event(self, call_id: str, output: str) -> dict[str, Any]:
        """
        툴 실행 결과를 다시 Realtime 대화에 넣는 이벤트입니다.

        포인트:
        - type은 function_call_output
        - 어떤 call_id의 결과인지 연결해줘야 함
        """

        return {
            "type": "conversation.item.create",
            "item": {
                "type": "function_call_output",
                "call_id": call_id,
                "output": output,
            },
        }

    def build_response_create_event(self) -> dict[str, Any]:
        """
        function_call_output을 conversation에 넣은 뒤,
        모델에게 "이제 그 결과를 바탕으로 최종 답변을 생성해" 라고 요청하는 이벤트입니다.

        Realtime function calling 흐름에서 이 단계가 빠지면
        툴 결과를 넣고도 모델이 최종 응답을 계속 생성하지 않을 수 있습니다.
        """

        return {
            "type": "response.create",
            "response": {
                "output_modalities": ["audio"],
            },
        }


def demo_review_flow() -> None:
    """
    코드 리뷰용 데모 함수입니다.

    실제 Realtime 서버 없이:
    - 어떤 session.update가 나가는지
    - 어떤 function call 이벤트를 받는다고 가정하는지
    - 그 결과 어떤 client event를 돌려주는지
    를 콘솔에서 확인할 수 있게 했습니다.
    """

    example = RealtimeToolingExample()

    print("=== 1) 세션 시작 시 보내는 session.update ===")
    print(json.dumps(example.build_session_update_event(), ensure_ascii=False, indent=2))

    print("\n=== 2) 서버가 DB 조회 tool call을 요청했다고 가정 ===")
    fake_db_event = {
        "type": "response.function_call_arguments.done",
        "call_id": "call_db_001",
        "name": "query_project_db",
        "arguments": json.dumps(
            {
                "query": "이번 주 일정 알려줘",
                "limit": 2,
            },
            ensure_ascii=False,
        ),
    }
    db_followups = example.handle_server_event(fake_db_event)
    print(json.dumps(db_followups, ensure_ascii=False, indent=2))

    print("\n=== 3) 서버가 웹 검색 tool call을 요청했다고 가정 ===")
    fake_web_event = {
        "type": "response.function_call_arguments.done",
        "call_id": "call_web_001",
        "name": "web_search",
        "arguments": json.dumps(
            {
                "query": "오늘 서울 날씨",
                "top_k": 2,
            },
            ensure_ascii=False,
        ),
    }
    web_followups = example.handle_server_event(fake_web_event)
    print(json.dumps(web_followups, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    demo_review_flow()
