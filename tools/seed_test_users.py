"""테스트 유저(test1/test2/test3) 적재 스크립트.

- test1: 프로필 + LongMemEval(0f05491a) 한국어 번역 세션 2개를 raw_sessions에 적재.
         기억 추출(extract)은 돌리지 않는다 → memory_facts에는 아무것도 넣지 않음.
- test2(조종성)/test3(양희성): 프로필만 생성, raw_sessions 없음.

멱등: 재실행해도 기존 api_key는 보존(ON CONFLICT에서 api_key 미갱신).
      test1 세션은 매번 비우고 다시 넣는다. johangjoo는 건드리지 않는다.
"""

from __future__ import annotations

import json
import secrets
import sys
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.database import ensure_schema, get_conn

TEST1_SESSIONS = ROOT / "data" / "lme_pick" / "test1_sessions_ko.json"


def gen_key() -> str:
    return "mk_" + secrets.token_hex(32)


USERS: list[dict[str, Any]] = [
    {
        "user_id": "test1",
        "user_name": "한지우",
        "age": 28,
        "persona": "친근하게 반말로 편하게 대화해줘.",
        "robot_name": "하루",
        "job": "회사원",
        "living_info": "1인 가구",
        "location": "서울특별시",
        "habit": "스타벅스를 자주 이용하고, 뷰티·쇼핑과 적립 포인트 관리에 관심이 많다.",
    },
    {
        "user_id": "test2",
        "user_name": "조종성",
        "age": 24,
        "persona": "정중하고 간결하게 존댓말로 대화해줘.",
        "robot_name": "코디",
        "job": "AI 개발자",
        "living_info": "1인 가구 개발자",
        "location": "서울특별시",
        "habit": "퇴근 후 사이드 프로젝트, 새 AI 모델과 논문 팔로업.",
    },
    {
        "user_id": "test3",
        "user_name": "양희성",
        "age": 27,
        "persona": "차분하고 실용적으로 대화해줘.",
        "robot_name": "네오",
        "job": "AI 개발자",
        "living_info": "동료와 함께 사는 개발자",
        "location": "경기도 성남시",
        "habit": "주말 오픈소스 기여, 러닝과 클라이밍.",
    },
]


def upsert_user(conn: Any, u: dict[str, Any]) -> str:
    """user를 upsert. 신규면 api_key 생성, 기존이면 api_key 보존. 적용된 api_key 반환."""
    row = conn.execute(
        """
        INSERT INTO users (
            user_id, user_name, age, birth_date, persona, robot_name,
            job, living_info, location, habit, api_key
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (user_id) DO UPDATE SET
            user_name = EXCLUDED.user_name,
            age = EXCLUDED.age,
            persona = EXCLUDED.persona,
            robot_name = EXCLUDED.robot_name,
            job = EXCLUDED.job,
            living_info = EXCLUDED.living_info,
            location = EXCLUDED.location,
            habit = EXCLUDED.habit
        RETURNING api_key
        """,
        (
            u["user_id"],
            u["user_name"],
            u.get("age"),
            u.get("birth_date"),
            u.get("persona"),
            u.get("robot_name"),
            u.get("job"),
            u.get("living_info"),
            u.get("location"),
            u.get("habit"),
            gen_key(),
        ),
    ).fetchone()
    return row["api_key"]


def replace_sessions(conn: Any, user_id: str, sessions: list[dict[str, Any]]) -> int:
    """user_id의 raw_sessions를 전부 비우고 새로 적재. extract는 하지 않는다."""
    conn.execute("DELETE FROM raw_sessions WHERE user_id = %s", (user_id,))
    inserted = 0
    for s in sessions:
        turns = s["turns"]
        raw_text = "\n".join(f"{t['role']}: {t['text']}" for t in turns)
        conn.execute(
            """
            INSERT INTO raw_sessions (session_id, user_id, character_id, session_date, transcript, raw_text)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                uuid4().hex,
                user_id,
                s.get("character_id"),
                date.fromisoformat(s["session_date"]),
                Jsonb(turns),
                raw_text,
            ),
        )
        inserted += 1
    return inserted


def main() -> None:
    test1_data = json.loads(TEST1_SESSIONS.read_text(encoding="utf-8"))
    ensure_schema()
    keys: dict[str, str] = {}
    with get_conn() as conn:
        for u in USERS:
            keys[u["user_id"]] = upsert_user(conn, u)
        n = replace_sessions(conn, "test1", test1_data["sessions"])

    print(f"test1 raw_sessions inserted: {n} (extract NOT run)")
    print("API keys:")
    for uid, key in keys.items():
        print(f"  {uid}: {key}")


if __name__ == "__main__":
    main()
