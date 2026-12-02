from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from server.character_memory import get_or_build_character_memory_pack
from server.database import ensure_schema, get_conn
import tools as realtime_tools


def main() -> int:
    args = parse_args()
    failures: list[str] = []

    print("[check] database schema")
    try:
        ensure_schema()
    except Exception as exc:
        print(f"  FAIL schema/database: {exc}")
        return 1
    print("  OK")

    with get_conn() as conn:
        user = conn.execute(
            "SELECT user_id, api_key FROM users WHERE user_id = %s",
            (args.user_id,),
        ).fetchone()
        if user is None:
            failures.append(f"user not found: {args.user_id}")
        else:
            print(f"[check] user {args.user_id}: OK")

        characters = conn.execute(
            """
            SELECT character_id, system_prompt, switch_rules
            FROM characters
            WHERE character_id IN ('study', 'cooking')
            ORDER BY character_id
            """
        ).fetchall()
        character_ids = {row["character_id"] for row in characters}
        if character_ids != {"study", "cooking"}:
            failures.append(f"expected study/cooking characters, got {sorted(character_ids)}")
        for row in characters:
            if not row.get("system_prompt"):
                failures.append(f"{row['character_id']} system_prompt is empty")
            if not row.get("switch_rules"):
                failures.append(f"{row['character_id']} switch_rules is empty")
        if not failures:
            print("[check] characters/prompts: OK")

        facts = conn.execute(
            """
            SELECT scope, owner_character_id, COUNT(*) AS count
            FROM memory_facts
            WHERE user_id = %s
            GROUP BY scope, owner_character_id
            ORDER BY scope, owner_character_id
            """,
            (args.user_id,),
        ).fetchall()
        print("[check] memory facts")
        for row in facts:
            owner = row["owner_character_id"] or "shared"
            print(f"  {row['scope']} / {owner}: {row['count']}")
        if not facts:
            failures.append("no seeded memory_facts found")

        sections = conn.execute(
            """
            SELECT section_key, cardinality(included_memory_ids) AS included_count
            FROM user_memory_sections
            WHERE user_id = %s
            ORDER BY section_key
            """,
            (args.user_id,),
        ).fetchall()
        section_keys = {row["section_key"] for row in sections}
        if section_keys != {"shared", "study", "cooking"}:
            failures.append(
                f"expected shared/study/cooking memory sections, got {sorted(section_keys)}"
            )
        elif any(int(row["included_count"] or 0) == 0 for row in sections):
            failures.append("one or more user_memory_sections has no included memories")
        else:
            print("[check] user_memory_sections cache: OK")

        for character_id in ("study", "cooking"):
            try:
                pack = get_or_build_character_memory_pack(
                    conn,
                    user_id=args.user_id,
                    character_id=character_id,
                    shared_limit=0,
                    private_limit=0,
                    reflection_limit=0,
                    max_prompt_chars=12000,
                )
            except Exception as exc:
                failures.append(f"{character_id} memory pack failed: {exc}")
                continue

            included_ids = pack["included_memory_ids"]
            included = conn.execute(
                """
                SELECT scope, owner_character_id, COUNT(*) AS count
                FROM memory_facts
                WHERE memory_id = ANY(%s)
                GROUP BY scope, owner_character_id
                """,
                (included_ids,),
            ).fetchall()
            leaked_owner = "cooking" if character_id == "study" else "study"
            leaked = [
                row for row in included
                if row["scope"] == "character_private"
                and row["owner_character_id"] == leaked_owner
            ]
            if leaked:
                failures.append(f"{character_id} pack leaked {leaked_owner} private memory")
            else:
                print(f"[check] {character_id} memory-pack MAP isolation: OK")
            if "## Character Prompt" not in pack["text"]:
                failures.append(f"{character_id} pack missing Character Prompt")
            if "## Character Switch Rules" not in pack["text"]:
                failures.append(f"{character_id} pack missing Character Switch Rules")

    tool_names = [tool["name"] for tool in realtime_tools.TOOL_DEFINITIONS]
    if len(tool_names) != len(set(tool_names)):
        failures.append(f"duplicate TOOL_DEFINITIONS names: {tool_names}")
    if "switch_character" not in tool_names or "recall_memory" not in tool_names:
        failures.append("switch_character/recall_memory missing from tool definitions")
    if realtime_tools.switch_character("cooking", score=6)["action"] != "switch_character_skipped":
        failures.append("switch_character did not skip below score 7")
    if realtime_tools.switch_character("cooking", score=8)["action"] != "switch_character":
        failures.append("switch_character did not switch at score 8")
    print("[check] realtime tool definitions/switch threshold: OK")

    if failures:
        print("\nFAILURES")
        for failure in failures:
            print(f"- {failure}")
        return 1

    print("\nREADY: local memory server and Realtime client can be tested.")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-id", default="user_default")
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(main())
