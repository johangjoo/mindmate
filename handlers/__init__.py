"""핸들러 모듈을 import 해서 이벤트 데코레이터 등록이 실행되게 만든다."""

from __future__ import annotations

if __package__ and "." in __package__:
    from . import function_call_handler  # noqa: F401
    from . import response_handler  # noqa: F401
    from . import session_handler  # noqa: F401
else:
    from handlers import function_call_handler  # noqa: F401
    from handlers import response_handler  # noqa: F401
    from handlers import session_handler  # noqa: F401
