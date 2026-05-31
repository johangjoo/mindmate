"""WRITE/READ 메모리 파이프라인 (Mem0식 fact 추출 + 임베딩 + 벡터 검색).

이번 단계는 1차 구현으로 모든 fact를 ADD로만 적재한다.
add/update/no-op/conflict 판단과 reflection, importance·recency 가중 검색은 이후 단계.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timezone
from typing import Any

import numpy as np
import psycopg
from openai import OpenAI


MODEL_EXTRACTION = os.getenv("MINDMATE_EXTRACTION_MODEL", "gpt-5.5")
MODEL_EMBEDDING = os.getenv("MINDMATE_EMBEDDING_MODEL", "text-embedding-3-small")
EMBED_DIM = 1536  # text-embedding-3-small 차원. 바꾸면 schema의 VECTOR(1536)도 함께 변경.

# Generative Agents식 검색 점수 가중치(기본 1:1:1)와 recency 일별 지수감쇠.
W_RELEVANCE = float(os.getenv("MINDMATE_W_RELEVANCE", "1.0"))
W_RECENCY = float(os.getenv("MINDMATE_W_RECENCY", "1.0"))
W_IMPORTANCE = float(os.getenv("MINDMATE_W_IMPORTANCE", "1.0"))
RECENCY_DECAY_PER_DAY = float(os.getenv("MINDMATE_RECENCY_DECAY", "0.99"))

_client: OpenAI | None = None


class MemoryConfigError(RuntimeError):
    """OpenAI 키 미설정 등 호출 전 구성 오류."""


def get_client() -> OpenAI:
    global _client
    if _client is None:
        if not os.getenv("OPENAI_API_KEY"):
            raise MemoryConfigError("OPENAI_API_KEY가 설정되지 않았습니다.")
        _client = OpenAI()
    return _client


def embed(text: str) -> list[float]:
    """text-embedding-3-small 임베딩(길이 1536)."""
    response = get_client().embeddings.create(model=MODEL_EMBEDDING, input=text)
    return response.data[0].embedding


EXTRACT_PROMPT = """다음 대화에서 장기적으로 기억할 가치가 있는 사실만 추출해라.
일회성 잡담(날씨/배고픔 등)이나 단순 인사는 제외한다.
반드시 아래 형태의 JSON 객체로만 출력한다: {"facts": [ {항목}, ... ]}
기억할 사실이 없으면 {"facts": []}.

각 항목 스키마:
{
  "content": "문장 1개로 정리된 사실",
  "memory_type": "preference|event|task|identity|relationship|routine|concern|knowledge 중 하나",
  "domain_tags": ["짧은 태그", ...],
  "importance": 1~5 정수,
  "event_time": "YYYY-MM-DD 또는 null"
}

대화:
---
{TEXT}
---
JSON 객체만 출력. 다른 설명 금지."""


def extract_facts(raw_text: str, session_date: date | None = None) -> list[dict[str, Any]]:
    """대화 원문에서 장기기억 사실 목록을 추출한다(LLM)."""
    if not raw_text.strip():
        return []
    response = get_client().chat.completions.create(
        model=MODEL_EXTRACTION,
        messages=[{"role": "user", "content": EXTRACT_PROMPT.replace("{TEXT}", raw_text)}],
        response_format={"type": "json_object"},
    )
    content = response.choices[0].message.content or ""
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        facts = data.get("facts", [])
    elif isinstance(data, list):
        facts = data
    else:
        facts = []
    return [f for f in facts if isinstance(f, dict)]


DECIDE_UPDATE_PROMPT = """다음 새 사실과 기존 유사 사실 후보를 비교해, 어떻게 처리할지 JSON 객체로만 답해라.

새 사실:
  content: {new_content}
  memory_type: {new_type}
  event_time: {new_event_time}

기존 유사 사실 후보:
{candidates_block}

판단 기준:
- ADD: 완전히 새로운 정보(후보들과 의미가 충분히 다름).
- UPDATE: 기존 사실 중 하나의 상태/선호/사실이 자연스럽게 갱신됨(예: 이사, 직업 변경, 취향 변화). target_id에 어떤 사실을 갱신하는지 명시.
- CONFLICT: 기존 사실과 모순됨(과거 진술이 틀렸음을 시사). target_id 명시.
- NOOP: 기존 후보 중 하나와 사실상 같은 내용(중복). target_id 명시.

다음 중 하나의 형태로만 출력:
{{"action":"ADD","reason":"<짧은 설명>"}}
{{"action":"UPDATE","target_id":<기존 memory_id>,"reason":"<짧은 설명>"}}
{{"action":"CONFLICT","target_id":<기존 memory_id>,"reason":"<짧은 설명>"}}
{{"action":"NOOP","target_id":<기존 memory_id>,"reason":"<짧은 설명>"}}

JSON 객체만 출력. 다른 텍스트 금지."""


def decide_update(
    new_fact: dict[str, Any], candidates: list[dict[str, Any]]
) -> dict[str, Any]:
    """새 사실 + 유사 후보 → {action, target_id?, reason}.

    후보가 없으면 호출 전에 ADD로 처리할 것. LLM 실패/파싱 실패 시 ADD로 폴백.
    """
    if not candidates:
        return {"action": "ADD", "reason": "no candidates"}
    block = "\n".join(
        f"- id={c['memory_id']} (type={c.get('memory_type') or '-'}, event={c.get('event_time') or '-'}, sim={c.get('sim', 0):.2f}): {c['content']}"
        for c in candidates
    )
    prompt = DECIDE_UPDATE_PROMPT.format(
        new_content=new_fact.get("content", ""),
        new_type=new_fact.get("memory_type") or "-",
        new_event_time=new_fact.get("event_time") or "-",
        candidates_block=block,
    )
    try:
        response = get_client().chat.completions.create(
            model=MODEL_EXTRACTION,
                messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
        )
        data = json.loads(response.choices[0].message.content or "{}")
    except (json.JSONDecodeError, Exception):
        return {"action": "ADD", "reason": "decide_update failed; fallback to ADD"}

    action = str(data.get("action", "ADD")).upper()
    if action not in {"ADD", "UPDATE", "NOOP", "CONFLICT"}:
        action = "ADD"
    result: dict[str, Any] = {"action": action, "reason": data.get("reason")}
    if action != "ADD":
        try:
            result["target_id"] = int(data.get("target_id"))
        except (TypeError, ValueError):
            # target_id가 없거나 잘못되면 안전하게 ADD로
            return {"action": "ADD", "reason": "invalid target_id; fallback to ADD"}
    return result


def store_facts(
    conn: psycopg.Connection,
    user_id: str,
    session_id: str,
    session_date: date | None,
    facts: list[dict[str, Any]],
    *,
    enable_update: bool = True,
) -> list[dict[str, Any]]:
    """추출된 사실을 임베딩해 memory_facts에 적재한다.

    enable_update=True 면 각 사실에 대해 유사 기존 사실(아직 유효한 것)을 검색해
    Mem0식으로 ADD/UPDATE/NOOP/CONFLICT를 판단한다.
    - ADD: 새 행 삽입
    - UPDATE/CONFLICT: 기존 행의 valid_until=오늘로 만료시키고 새 행 삽입
    - NOOP: 새 행을 삽입하지 않음

    반환: 각 사실에 대한 처리 결과 목록 [{action, content, fact?, expired_id?, reason}].
    """
    results: list[dict[str, Any]] = []
    for fact in facts:
        content = (fact.get("content") or "").strip()
        if not content:
            continue
        vector = np.asarray(embed(content), dtype=np.float32)

        candidates: list[dict[str, Any]] = []
        if enable_update:
            candidates = conn.execute(
                """
                SELECT memory_id, content, memory_type, event_time, created_at,
                       1 - (embedding <=> %s) AS sim
                FROM memory_facts
                WHERE user_id = %s AND embedding IS NOT NULL
                  AND (valid_until IS NULL OR valid_until > CURRENT_DATE)
                ORDER BY embedding <=> %s
                LIMIT 3
                """,
                (vector, user_id, vector),
            ).fetchall()

        decision = decide_update(fact, candidates) if candidates else {
            "action": "ADD",
            "reason": "no candidates",
        }
        action = decision["action"]
        target_id = decision.get("target_id")
        expired_id: int | None = None
        new_row: dict[str, Any] | None = None

        if action in {"UPDATE", "CONFLICT"} and target_id:
            row = conn.execute(
                """
                UPDATE memory_facts SET valid_until = CURRENT_DATE
                WHERE memory_id = %s AND user_id = %s
                RETURNING memory_id
                """,
                (target_id, user_id),
            ).fetchone()
            if row:
                expired_id = row["memory_id"]

        if action != "NOOP":
            new_row = conn.execute(
                """
                INSERT INTO memory_facts (user_id, content, memory_type, domain_tags,
                                          importance, event_time, source_session_id, embedding)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING memory_id, user_id, content, memory_type, domain_tags, importance,
                          event_time, valid_until, source_session_id, created_at
                """,
                (
                    user_id,
                    content,
                    fact.get("memory_type"),
                    fact.get("domain_tags") or [],
                    _as_importance(fact.get("importance")),
                    _parse_date(fact.get("event_time"), session_date),
                    session_id,
                    vector,
                ),
            ).fetchone()

        results.append({
            "action": action,
            "content": content,
            "fact": new_row,
            "expired_id": expired_id,
            "reason": decision.get("reason"),
        })
    return results


def retrieve(
    conn: psycopg.Connection, user_id: str, query: str, k: int = 5
) -> list[dict[str, Any]]:
    """질문 임베딩으로 코사인 유사 top-k 사실을 검색한다(score = 코사인 유사도)."""
    qvec = np.asarray(embed(query), dtype=np.float32)
    return conn.execute(
        """
        SELECT memory_id, user_id, content, memory_type, domain_tags, importance,
               event_time, valid_until, source_session_id, created_at,
               1 - (embedding <=> %s) AS score
        FROM memory_facts
        WHERE user_id = %s AND embedding IS NOT NULL
          AND (valid_until IS NULL OR valid_until > CURRENT_DATE)
        ORDER BY embedding <=> %s
        LIMIT %s
        """,
        (qvec, user_id, qvec, k),
    ).fetchall()


REFLECT_PROMPT = """다음은 한 사용자에 대해 누적된 활성 사실 목록이다.

사실 목록:
{facts_block}

이 사실들을 종합해, 사용자에 대해 더 높은 수준의 통찰(reflection)을 최대 {max_reflections}개 만들어라.

규칙:
- summary는 단일 사실의 재진술이 아니라, 여러 사실을 묶어 도출되는 **종합적 통찰** 한 문장이어야 한다.
- source_ids에는 그 통찰의 근거가 되는 사실 id들을 포함한다(2개 이상 권장, 단일 사실 통찰은 피한다).
- 통찰거리가 부족하면 빈 배열로 답해도 된다.

다음 JSON 객체만 출력. 다른 텍스트 금지.
{{"reflections":[{{"summary":"<한 문장 통찰>","source_ids":[<id>,<id>,...]}}]}}"""


def reflect(
    conn: psycopg.Connection,
    user_id: str,
    limit: int = 20,
    since: date | None = None,
    max_reflections: int = 3,
) -> list[dict[str, Any]]:
    """누적 facts에서 상위 통찰을 합성해 reflections 테이블에 적재한다.

    - 활성 facts 중 최근/중요 순으로 `limit`개를 LLM에 넘긴다.
    - `since`가 주어지면 event_time/created_at 그 이후만.
    - 후보가 2개 미만이면 합성 시도하지 않는다.
    반환: 적재된 reflection 행 목록.
    """
    where = "WHERE user_id = %s AND (valid_until IS NULL OR valid_until > CURRENT_DATE)"
    params: list[Any] = [user_id]
    if since is not None:
        where += " AND (COALESCE(event_time, created_at::date) >= %s)"
        params.append(since)
    candidates = conn.execute(
        f"""
        SELECT memory_id, content, memory_type, importance, event_time, created_at
        FROM memory_facts
        {where}
        ORDER BY COALESCE(event_time, created_at::date) DESC NULLS LAST,
                 importance DESC NULLS LAST, memory_id DESC
        LIMIT %s
        """,
        (*params, limit),
    ).fetchall()
    if len(candidates) < 2:
        return []

    facts_block = "\n".join(
        f"[id={c['memory_id']}] (type={c.get('memory_type') or '-'}, importance={c.get('importance') or '-'},"
        f" event={c.get('event_time') or '-'}) {c['content']}"
        for c in candidates
    )
    prompt = REFLECT_PROMPT.format(facts_block=facts_block, max_reflections=max_reflections)
    try:
        response = get_client().chat.completions.create(
            model=MODEL_EXTRACTION,
                messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
        )
        data = json.loads(response.choices[0].message.content or "{}")
    except Exception:
        return []

    raw_items = data.get("reflections", []) if isinstance(data, dict) else []
    valid_ids = {c["memory_id"] for c in candidates}
    items: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        summary = (item.get("summary") or "").strip()
        if not summary:
            continue
        source_ids = [int(x) for x in (item.get("source_ids") or []) if isinstance(x, (int, str)) and str(x).isdigit()]
        source_ids = [mid for mid in source_ids if mid in valid_ids]
        if not source_ids:
            continue
        items.append({"summary": summary, "source_ids": source_ids})

    inserted: list[dict[str, Any]] = []
    for item in items:
        vector = np.asarray(embed(item["summary"]), dtype=np.float32)
        row = conn.execute(
            """
            INSERT INTO reflections (user_id, summary, source_memory_ids, embedding)
            VALUES (%s, %s, %s, %s)
            RETURNING reflection_id, user_id, summary, source_memory_ids, created_at
            """,
            (user_id, item["summary"], item["source_ids"], vector),
        ).fetchone()
        inserted.append(row)
    return inserted


def build_memory_block(
    conn: psycopg.Connection,
    user_id: str,
    k_reflections: int = 5,
    m_facts: int = 12,
    recent_split: float = 0.5,
) -> dict[str, Any]:
    """세션 시작 시 Realtime `instructions`에 끼울 메모리 블록을 조립한다.

    구조는 OpenAI 공식 Realtime 프롬프팅 가이드의 권장 패턴을 따른다:
    `Context` 하위에 `Current Insights / Recent Memory / Background / User Profile`.
    이 단계에선 **망각(`valid_until`) 필터를 적용하지 않는다** — 모든 fact 후보풀에 포함.
    세션 시작 시점에는 사용자 질문이 없어 코사인 relevance 신호를 못 쓰므로,
    `recency`(event_time 일별 지수감쇠)와 `importance`(/5)만 후보풀 안에서 min-max
    정규화 후 가중합으로 상위 `m_facts`개를 뽑고, 그 안에서 `recency` 정규값이
    `recent_split` 이상인 것을 Recent, 미만을 Background로 분리한다.
    """
    user = conn.execute(
        """
        SELECT user_name, age, job, location, habit, persona
        FROM users WHERE user_id = %s
        """,
        (user_id,),
    ).fetchone()

    reflections = conn.execute(
        """
        SELECT summary, created_at
        FROM reflections WHERE user_id = %s
        ORDER BY created_at DESC
        LIMIT %s
        """,
        (user_id, k_reflections),
    ).fetchall()

    fact_rows = conn.execute(
        """
        SELECT memory_id, content, importance, event_time, created_at
        FROM memory_facts WHERE user_id = %s
        """,
        (user_id,),
    ).fetchall()

    recent_facts: list[dict[str, Any]] = []
    background_facts: list[dict[str, Any]] = []
    if fact_rows:
        now = datetime.now(timezone.utc)
        for row in fact_rows:
            row["recency_raw"] = RECENCY_DECAY_PER_DAY ** _age_days(row, now)
            row["importance_raw"] = float(row.get("importance") or 3)
        _minmax(fact_rows, "recency_raw", "recency")
        _minmax(fact_rows, "importance_raw", "importance_score")
        for row in fact_rows:
            row["score"] = (
                W_RECENCY * row["recency"] + W_IMPORTANCE * row["importance_score"]
            )
        fact_rows.sort(key=lambda r: r["score"], reverse=True)
        top = fact_rows[:m_facts]
        recent_facts = [r for r in top if r["recency"] >= recent_split]
        background_facts = [r for r in top if r["recency"] < recent_split]

    lines: list[str] = ["## Context", ""]
    if reflections:
        lines.append("### Current Insights")
        for ref in reflections:
            lines.append(f"- {ref['summary']}")
        lines.append("")
    if recent_facts:
        lines.append("### Recent Memory")
        for fact in recent_facts:
            evt = f" (출처: {fact['event_time']})" if fact.get("event_time") else ""
            lines.append(f"- {fact['content']}{evt}")
        lines.append("")
    if background_facts:
        lines.append("### Background")
        for fact in background_facts:
            evt = f" (출처: {fact['event_time']})" if fact.get("event_time") else ""
            lines.append(f"- {fact['content']}{evt}")
        lines.append("")
    if user:
        lines.append("### User Profile")
        if user.get("user_name"):
            lines.append(f"- 이름: {user['user_name']}")
        if user.get("age"):
            lines.append(f"- 나이: {user['age']}")
        if user.get("job"):
            lines.append(f"- 직업: {user['job']}")
        if user.get("location"):
            lines.append(f"- 거주: {user['location']}")
        if user.get("habit"):
            lines.append(f"- 취미·습관: {user['habit']}")
        if user.get("persona"):
            lines.append(f"- 페르소나 지시: {user['persona']}")
        lines.append("")

    text = "\n".join(lines).rstrip() + "\n"
    return {
        "text": text,
        "counts": {
            "reflections": len(reflections),
            "recent": len(recent_facts),
            "background": len(background_facts),
            "facts_total": len(fact_rows),
            "user_profile": bool(user),
        },
    }


def rebuild_and_store_memory_prompt(
    conn: psycopg.Connection,
    user_id: str,
    k_reflections: int = 5,
    m_facts: int = 12,
    recent_split: float = 0.5,
) -> dict[str, Any]:
    """build_memory_block으로 프롬프트를 재조립해 users.memory_prompt에 덮어쓴다.

    세션 종료(extract) 직후 호출해 "최종 메모리 프롬프트"를 항상 최신으로 유지한다.
    반환: build_memory_block 결과({text, counts}) + updated_at.
    """
    block = build_memory_block(
        conn, user_id,
        k_reflections=k_reflections, m_facts=m_facts, recent_split=recent_split,
    )
    row = conn.execute(
        """
        UPDATE users
        SET memory_prompt = %s, memory_prompt_updated_at = NOW()
        WHERE user_id = %s
        RETURNING memory_prompt_updated_at
        """,
        (block["text"], user_id),
    ).fetchone()
    block["updated_at"] = (
        row["memory_prompt_updated_at"].isoformat() if row and row["memory_prompt_updated_at"] else None
    )
    return block


def retrieve_reflections(
    conn: psycopg.Connection, user_id: str, query: str, k: int = 5
) -> list[dict[str, Any]]:
    """질문 임베딩으로 reflections 코사인 top-k 검색."""
    qvec = np.asarray(embed(query), dtype=np.float32)
    return conn.execute(
        """
        SELECT reflection_id, user_id, summary, source_memory_ids, created_at,
               1 - (embedding <=> %s) AS score
        FROM reflections
        WHERE user_id = %s AND embedding IS NOT NULL
        ORDER BY embedding <=> %s
        LIMIT %s
        """,
        (qvec, user_id, qvec, k),
    ).fetchall()


def retrieve_ranked(
    conn: psycopg.Connection,
    user_id: str,
    query: str,
    k: int = 5,
    pool: int = 20,
) -> list[dict[str, Any]]:
    """Generative Agents식 가중 검색.

    1) 벡터 유사도로 후보 `pool`개를 먼저 가져오고,
    2) relevance(코사인)·recency(event_time 기준 일별 지수감쇠)·importance를
       후보 집합 안에서 min-max 정규화한 뒤,
    3) 가중합 score로 재정렬해 상위 `k`개를 반환한다.
    각 결과에 정규화된 컴포넌트(relevance/recency/importance_score)와 최종 score를 담는다.
    """
    qvec = np.asarray(embed(query), dtype=np.float32)
    rows = conn.execute(
        """
        SELECT memory_id, user_id, content, memory_type, domain_tags, importance,
               event_time, valid_until, source_session_id, created_at,
               1 - (embedding <=> %s) AS relevance_raw
        FROM memory_facts
        WHERE user_id = %s AND embedding IS NOT NULL
          AND (valid_until IS NULL OR valid_until > CURRENT_DATE)
        ORDER BY embedding <=> %s
        LIMIT %s
        """,
        (qvec, user_id, qvec, pool),
    ).fetchall()
    if not rows:
        return []

    now = datetime.now(timezone.utc)
    for row in rows:
        row["recency_raw"] = RECENCY_DECAY_PER_DAY ** _age_days(row, now)
        row["importance_raw"] = float(row["importance"] or 3)

    _minmax(rows, "relevance_raw", "relevance")
    _minmax(rows, "recency_raw", "recency")
    _minmax(rows, "importance_raw", "importance_score")
    for row in rows:
        row["score"] = (
            W_RELEVANCE * row["relevance"]
            + W_RECENCY * row["recency"]
            + W_IMPORTANCE * row["importance_score"]
        )

    rows.sort(key=lambda r: r["score"], reverse=True)
    return rows[:k]


def _age_days(row: dict[str, Any], now: datetime) -> float:
    event_time = row.get("event_time")
    created_at = row.get("created_at")
    if isinstance(event_time, date):
        ts = datetime(event_time.year, event_time.month, event_time.day, tzinfo=timezone.utc)
    elif isinstance(created_at, datetime):
        ts = created_at if created_at.tzinfo else created_at.replace(tzinfo=timezone.utc)
    else:
        return 0.0
    return max(0.0, (now - ts).total_seconds() / 86400.0)


def _minmax(rows: list[dict[str, Any]], src: str, dst: str) -> None:
    values = [row[src] for row in rows]
    lo, hi = min(values), max(values)
    span = hi - lo
    for row in rows:
        row[dst] = 0.0 if span == 0 else (row[src] - lo) / span


def _as_importance(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 3
    return min(5, max(1, n))


def _parse_date(value: Any, fallback: date | None) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text and text.lower() != "null":
            try:
                return date.fromisoformat(text[:10])
            except ValueError:
                pass
    return fallback
