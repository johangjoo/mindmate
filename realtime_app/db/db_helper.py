"""사용자 정보, 대화 요약, 원문 메시지를 SQL로 다루는 헬퍼 모음.

이 파일은 메모리 구조를 관계형 테이블로 정리한 버전이다.
의도는 다음과 같다.

- `users` 테이블: 사용자 기본 정보 역할
- `conversation_summaries` 테이블: 요약, 할 일, 장기기억 역할
- `raw_messages` 테이블: 원문 대화 로그 역할

코드는 읽기 쉽게 역할별 함수로 나누고,
나중에 테이블이 더 늘어나도 같은 패턴으로 확장할 수 있게 구성했다.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

if __package__ and "." in __package__:
    from ..config import DATABASE_PATH, DEFAULT_USER_ID, STM_MAX_PAIRS
else:
    from config import DATABASE_PATH, DEFAULT_USER_ID, STM_MAX_PAIRS


def _utc_now_iso() -> str:
    """현재 UTC 시간을 ISO-8601 문자열로 만든다."""
    return datetime.now(timezone.utc).isoformat()


def _new_id(prefix: str) -> str:
    """사람이 보기에 구분하기 쉬운 애플리케이션용 ID를 만든다."""
    return f"{prefix}_{uuid.uuid4().hex}"


def _resolve_user_id(user_id: str | None) -> str:
    """사용자 ID가 비어 있으면 기본 사용자 ID를 대신 사용한다."""
    value = (user_id or "").strip()
    return value or DEFAULT_USER_ID


def _normalize_keywords(keywords: list[Any]) -> list[str]:
    """키워드 목록에서 빈 값과 중복 값을 제거한다."""
    normalized: list[str] = []
    seen: set[str] = set()
    for keyword in keywords:
        value = str(keyword).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        normalized.append(value)
    return normalized


def _json_dumps(value: Any) -> str:
    """JSON 컬럼은 한 가지 방식으로 직렬화해 저장한다."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _json_loads(value: str | None, fallback: Any) -> Any:
    """JSON 컬럼을 읽을 때 오류가 나면 기본값으로 안전하게 돌려준다."""
    if not value:
        return fallback
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return fallback


def _resolve_db_path(db_path: str | None = None) -> Path:
    """로컬 DB 파일 경로를 정하고, 상위 폴더가 없으면 함께 만든다."""
    path = Path(db_path or DATABASE_PATH).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _connect(db_path: str | None = None) -> sqlite3.Connection:
    """로컬 DB 연결을 열고, 필요한 테이블이 없으면 먼저 만든다."""
    conn = sqlite3.connect(_resolve_db_path(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _initialize_schema(conn)
    return conn


@contextmanager
def _managed_connection(db_path: str | None = None):
    """연결을 열고, 작업이 끝나면 commit 후 안전하게 닫아 준다."""
    conn = _connect(db_path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _initialize_schema(conn: sqlite3.Connection) -> None:
    """핵심 테이블과 인덱스를 한 번에 준비한다."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            age INTEGER,
            job TEXT,
            persona TEXT,
            profile_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS conversation_summaries (
            summary_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            interaction_id TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'conversation',
            summary_text TEXT NOT NULL,
            tasks_json TEXT NOT NULL DEFAULT '[]',
            keywords_json TEXT NOT NULL DEFAULT '[]',
            source_message_ids_json TEXT NOT NULL DEFAULT '[]',
            importance REAL NOT NULL DEFAULT 1.0,
            status TEXT NOT NULL DEFAULT 'active',
            supersedes_summary_id TEXT,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(user_id)
        );

        CREATE TABLE IF NOT EXISTS raw_messages (
            message_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            interaction_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            sequence_no INTEGER NOT NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(user_id)
        );

        CREATE TABLE IF NOT EXISTS diaries (
            diary_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            original_text TEXT NOT NULL,
            summary_text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(user_id)
        );

        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            task_description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            due_date TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(user_id)
        );

        CREATE INDEX IF NOT EXISTS idx_conversation_summaries_user_created
            ON conversation_summaries (user_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_conversation_summaries_user_interaction
            ON conversation_summaries (user_id, interaction_id);
        CREATE INDEX IF NOT EXISTS idx_conversation_summaries_status
            ON conversation_summaries (user_id, status);
        CREATE INDEX IF NOT EXISTS idx_raw_messages_user_created
            ON raw_messages (user_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_raw_messages_user_interaction
            ON raw_messages (user_id, interaction_id, sequence_no);
        """
    )


def save_diary(
    user_id: str | None,
    original_text: str,
    summary_text: str,
    db_path: str | None = None,
) -> dict[str, Any]:
    """일기(요약문)를 저장한다."""
    resolved_user_id = _resolve_user_id(user_id)
    diary_id = _new_id("diary")
    now = _utc_now_iso()

    with _managed_connection(db_path) as conn:
        _ensure_user_exists(conn, resolved_user_id)
        conn.execute(
            """
            INSERT INTO diaries (diary_id, user_id, original_text, summary_text, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (diary_id, resolved_user_id, original_text, summary_text, now),
        )
        row = conn.execute(
            "SELECT * FROM diaries WHERE diary_id = ?", (diary_id,)
        ).fetchone()
        return dict(row)


def save_task(
    user_id: str | None,
    task_description: str,
    due_date: str | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """할 일을 저장한다."""
    resolved_user_id = _resolve_user_id(user_id)
    task_id = _new_id("task")
    now = _utc_now_iso()

    with _managed_connection(db_path) as conn:
        _ensure_user_exists(conn, resolved_user_id)
        conn.execute(
            """
            INSERT INTO tasks (task_id, user_id, task_description, status, due_date, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (task_id, resolved_user_id, task_description, "pending", due_date, now, now),
        )
        row = conn.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        return dict(row)


def initialize_database(db_path: str | None = None) -> str:
    """DB 파일과 기본 스키마를 미리 생성한다."""
    with _managed_connection(db_path):
        pass
    return str(_resolve_db_path(db_path))


def _row_to_user(row: sqlite3.Row | None) -> dict[str, Any]:
    """사용자 행을 API에서 쓰기 쉬운 딕셔너리로 바꾼다."""
    if row is None:
        return {}
    data = dict(row)
    data["profile"] = _json_loads(data.pop("profile_json", "{}"), {})
    return data


def _row_to_summary(row: sqlite3.Row | None) -> dict[str, Any]:
    """요약 행을 API에서 쓰기 쉬운 딕셔너리로 바꾼다."""
    if row is None:
        return {}
    data = dict(row)
    data["tasks"] = _json_loads(data.pop("tasks_json", "[]"), [])
    data["keywords"] = _json_loads(data.pop("keywords_json", "[]"), [])
    data["source_message_ids"] = _json_loads(
        data.pop("source_message_ids_json", "[]"),
        [],
    )
    data["metadata"] = _json_loads(data.pop("metadata_json", "{}"), {})
    return data


def _row_to_message(row: sqlite3.Row | None) -> dict[str, Any]:
    """원문 메시지 행을 API에서 쓰기 쉬운 딕셔너리로 바꾼다."""
    if row is None:
        return {}
    data = dict(row)
    data["metadata"] = _json_loads(data.pop("metadata_json", "{}"), {})
    return data


def _ensure_user_exists(conn: sqlite3.Connection, user_id: str) -> None:
    """사용자 행이 없을 때 임시 사용자 한 건을 자동으로 만든다."""
    row = conn.execute(
        "SELECT user_id FROM users WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    if row is not None:
        return

    now = _utc_now_iso()
    placeholder_profile = {
        "name": user_id,
        "age": None,
        "job": None,
        "persona": None,
        "auto_created": True,
    }
    conn.execute(
        """
        INSERT INTO users (
            user_id, name, age, job, persona, profile_json, created_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            user_id,
            None,
            None,
            None,
            _json_dumps(placeholder_profile),
            now,
            now,
        ),
    )


def upsert_user_profile(
    user_id: str | None,
    name: str | None = None,
    age: int | None = None,
    job: str | None = None,
    persona: str | None = None,
    profile: dict[str, Any] | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """사용자 프로필을 새로 만들거나 수정한다."""
    resolved_user_id = _resolve_user_id(user_id)
    now = _utc_now_iso()

    with _managed_connection(db_path) as conn:
        existing = conn.execute(
            "SELECT * FROM users WHERE user_id = ?",
            (resolved_user_id,),
        ).fetchone()

        if existing is None and not name:
            raise ValueError("name is required when creating a new user profile")

        existing_profile = _json_loads(
            existing["profile_json"] if existing is not None else "{}",
            {},
        )
        merged_profile = {**existing_profile, **(profile or {})}

        final_name = name if name is not None else existing["name"]
        final_age = age if age is not None else existing["age"] if existing else None
        final_job = job if job is not None else existing["job"] if existing else None
        final_persona = (
            persona if persona is not None else existing["persona"] if existing else None
        )

        merged_profile.update(
            {
                "name": final_name,
                "age": final_age,
                "job": final_job,
                "persona": final_persona,
            }
        )

        if existing is None:
            conn.execute(
                """
                INSERT INTO users (
                    user_id, name, age, job, persona, profile_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_user_id,
                    final_name,
                    final_age,
                    final_job,
                    final_persona,
                    _json_dumps(merged_profile),
                    now,
                    now,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE users
                SET name = ?, age = ?, job = ?, persona = ?, profile_json = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (
                    final_name,
                    final_age,
                    final_job,
                    final_persona,
                    _json_dumps(merged_profile),
                    now,
                    resolved_user_id,
                ),
            )

        row = conn.execute(
            "SELECT * FROM users WHERE user_id = ?",
            (resolved_user_id,),
        ).fetchone()
        return _row_to_user(row)


def get_user_profile(user_id: str | None, db_path: str | None = None) -> dict[str, Any]:
    """사용자 프로필 한 건을 조회한다."""
    resolved_user_id = _resolve_user_id(user_id)
    with _managed_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE user_id = ?",
            (resolved_user_id,),
        ).fetchone()
    return _row_to_user(row)


def save_raw_message(
    user_id: str | None,
    role: str,
    content: str,
    interaction_id: str | None = None,
    sequence_no: int | None = None,
    metadata: dict[str, Any] | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """원문 메시지 한 건을 저장한다."""
    resolved_user_id = _resolve_user_id(user_id)
    resolved_interaction_id = (interaction_id or "").strip() or _new_id("turn")
    normalized_role = role.strip().lower()
    if normalized_role not in {"system", "user", "assistant", "tool"}:
        raise ValueError("role must be one of: system, user, assistant, tool")

    now = _utc_now_iso()

    with _managed_connection(db_path) as conn:
        _ensure_user_exists(conn, resolved_user_id)
        if sequence_no is None:
            row = conn.execute(
                """
                SELECT COALESCE(MAX(sequence_no), 0) AS max_sequence
                FROM raw_messages
                WHERE user_id = ? AND interaction_id = ?
                """,
                (resolved_user_id, resolved_interaction_id),
            ).fetchone()
            sequence_no = int(row["max_sequence"]) + 1

        message_id = _new_id("msg")
        conn.execute(
            """
            INSERT INTO raw_messages (
                message_id, user_id, interaction_id, role, content,
                sequence_no, metadata_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                message_id,
                resolved_user_id,
                resolved_interaction_id,
                normalized_role,
                content,
                sequence_no,
                _json_dumps(metadata or {}),
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM raw_messages WHERE message_id = ?",
            (message_id,),
        ).fetchone()
        return _row_to_message(row)


def get_recent_raw_messages(
    user_id: str | None,
    limit: int = 10,
    interaction_id: str | None = None,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """최근 원문 메시지를 조회한다."""
    resolved_user_id = _resolve_user_id(user_id)
    safe_limit = max(1, limit)
    query = """
        SELECT *
        FROM raw_messages
        WHERE user_id = ?
    """
    params: list[Any] = [resolved_user_id]
    if interaction_id:
        query += " AND interaction_id = ?"
        params.append(interaction_id)
    query += " ORDER BY created_at DESC, sequence_no DESC LIMIT ?"
    params.append(safe_limit)

    with _managed_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()

    messages = [_row_to_message(row) for row in rows]
    messages.reverse()
    return messages


def search_raw_messages(
    user_id: str | None,
    query: str,
    limit: int = 10,
    role: str | None = None,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """원문 메시지에서 키워드를 검색한다."""
    resolved_user_id = _resolve_user_id(user_id)
    safe_limit = max(1, limit)
    sql = """
        SELECT *
        FROM raw_messages
        WHERE user_id = ?
          AND content LIKE ? COLLATE NOCASE
    """
    params: list[Any] = [resolved_user_id, f"%{query.strip()}%"]
    if role:
        sql += " AND role = ?"
        params.append(role.strip().lower())
    sql += " ORDER BY created_at DESC, sequence_no DESC LIMIT ?"
    params.append(safe_limit)

    with _managed_connection(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_message(row) for row in rows]


def save_conversation_summary(
    user_id: str | None,
    summary_text: str,
    interaction_id: str | None = None,
    category: str = "conversation",
    tasks: list[str] | None = None,
    keywords: list[str] | None = None,
    importance: float = 1.0,
    source_message_ids: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    status: str = "active",
    supersedes_summary_id: str | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """장기기억용 대화 요약 한 건을 저장한다."""
    resolved_user_id = _resolve_user_id(user_id)
    resolved_interaction_id = (interaction_id or "").strip() or _new_id("turn")
    summary_id = _new_id("sum")
    now = _utc_now_iso()

    with _managed_connection(db_path) as conn:
        _ensure_user_exists(conn, resolved_user_id)
        conn.execute(
            """
            INSERT INTO conversation_summaries (
                summary_id, user_id, interaction_id, category, summary_text,
                tasks_json, keywords_json, source_message_ids_json, importance,
                status, supersedes_summary_id, metadata_json, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                summary_id,
                resolved_user_id,
                resolved_interaction_id,
                category.strip() or "conversation",
                summary_text,
                _json_dumps(tasks or []),
                _json_dumps(_normalize_keywords(keywords or [])),
                _json_dumps(source_message_ids or []),
                float(importance),
                status,
                supersedes_summary_id,
                _json_dumps(metadata or {}),
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM conversation_summaries WHERE summary_id = ?",
            (summary_id,),
        ).fetchone()
        return _row_to_summary(row)


def get_recent_conversation_summaries(
    user_id: str | None,
    limit: int = 5,
    category: str | None = None,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """최근 저장된 활성 요약을 조회한다."""
    resolved_user_id = _resolve_user_id(user_id)
    safe_limit = max(1, limit)
    query = """
        SELECT *
        FROM conversation_summaries
        WHERE user_id = ? AND status = 'active'
    """
    params: list[Any] = [resolved_user_id]
    if category:
        query += " AND category = ?"
        params.append(category)
    query += " ORDER BY created_at DESC LIMIT ?"
    params.append(safe_limit)

    with _managed_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
    return [_row_to_summary(row) for row in rows]


def search_conversation_summaries(
    user_id: str | None,
    query: str,
    category: Optional[str] = None,
    limit: int = 5,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """대화 요약을 검색한다."""
    resolved_user_id = _resolve_user_id(user_id)
    safe_limit = max(1, limit)
    like_query = f"%{query.strip()}%"
    sql = """
        SELECT *
        FROM conversation_summaries
        WHERE user_id = ?
          AND status = 'active'
          AND (
              summary_text LIKE ? COLLATE NOCASE
              OR keywords_json LIKE ? COLLATE NOCASE
              OR category LIKE ? COLLATE NOCASE
          )
    """
    params: list[Any] = [resolved_user_id, like_query, like_query, like_query]
    if category:
        sql += " AND category = ?"
        params.append(category)
    sql += " ORDER BY importance DESC, created_at DESC LIMIT ?"
    params.append(safe_limit)

    with _managed_connection(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_summary(row) for row in rows]


def get_user_context(
    user_id: str | None,
    summary_limit: int = 5,
    message_limit: int = 10,
    db_path: str | None = None,
) -> dict[str, Any]:
    """한 사용자의 대화 맥락을 한 번에 묶어 돌려준다."""
    resolved_user_id = _resolve_user_id(user_id)
    return {
        "user_id": resolved_user_id,
        "profile": get_user_profile(resolved_user_id, db_path=db_path),
        "recent_summaries": get_recent_conversation_summaries(
            resolved_user_id,
            limit=summary_limit,
            db_path=db_path,
        ),
        "recent_messages": get_recent_raw_messages(
            resolved_user_id,
            limit=message_limit,
            db_path=db_path,
        ),
    }


def save_short_term_memory(user_id: str, user_msg: str, ai_response: str) -> None:
    """단기기억 저장 함수."""
    interaction_id = _new_id("turn")
    save_raw_message(user_id, "user", user_msg, interaction_id=interaction_id)
    save_raw_message(user_id, "assistant", ai_response, interaction_id=interaction_id)


def get_short_term_memory(user_id: str) -> list[str]:
    """최근 원문 메시지를 문자열 목록으로 돌려준다."""
    limit = max(1, STM_MAX_PAIRS * 2)
    messages = get_recent_raw_messages(user_id, limit=limit)
    return [f"{item['role'].title()}: {item['content']}" for item in messages]


def clear_short_term_memory(user_id: str) -> None:
    """특정 사용자의 원문 메시지를 비운다."""
    resolved_user_id = _resolve_user_id(user_id)
    with _managed_connection() as conn:
        conn.execute(
            "DELETE FROM raw_messages WHERE user_id = ?",
            (resolved_user_id,),
        )


def save_long_term_memory(
    user_id: str,
    category: str,
    normalized_fact: str,
    keywords: list[str] | None = None,
    confidence: float = 1.0,
    source_interaction_id: str | None = None,
    embedding: list[float] | None = None,
) -> str:
    """요약 저장 함수로 연결한다."""
    summary = save_conversation_summary(
        user_id=user_id,
        summary_text=normalized_fact,
        interaction_id=source_interaction_id,
        category=category,
        keywords=keywords,
        importance=confidence,
        metadata={"embedding": embedding or []},
    )
    return str(summary.get("summary_id", ""))


def search_long_term_memory(
    user_id: str,
    keyword: str,
    category: Optional[str] = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """요약 검색 함수로 연결한다."""
    return search_conversation_summaries(
        user_id=user_id,
        query=keyword,
        category=category,
        limit=limit,
    )


def update_long_term_memory(
    user_id: str,
    target_memory_id: str,
    new_normalized_fact: str,
    category: str,
    keywords: list[str] | None = None,
    confidence: float = 1.0,
    source_interaction_id: str | None = None,
) -> str:
    """기존 기억을 갱신 상태로 바꾸고 새 요약 행을 추가한다."""
    resolved_user_id = _resolve_user_id(user_id)
    now = _utc_now_iso()

    with _managed_connection() as conn:
        conn.execute(
            """
            UPDATE conversation_summaries
            SET status = 'updated', updated_at = ?
            WHERE summary_id = ? AND user_id = ? AND status = 'active'
            """,
            (now, target_memory_id, resolved_user_id),
        )

    updated = save_conversation_summary(
        user_id=resolved_user_id,
        summary_text=new_normalized_fact,
        interaction_id=source_interaction_id,
        category=category,
        keywords=keywords,
        importance=confidence,
        supersedes_summary_id=target_memory_id,
    )
    return str(updated.get("summary_id", ""))


def get_recent_long_term_memories(
    user_id: str,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """최근 요약 목록을 돌려준다."""
    return get_recent_conversation_summaries(user_id=user_id, limit=limit)
