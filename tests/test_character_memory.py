"""Common per-user packs; optional PostgreSQL checks use TEMP tables only."""
import os
import unittest
from unittest.mock import Mock, patch

from server import character_memory as memory


USER = dict(user_id="u", user_name="고객님", robot_name="마인드 메이트", persona="짧은 반말")


def section():
    return dict(section_key="shared", section_text="## Shared Memory\n- 일정 기록 (2026-12-01)\n",
                included_memory_ids=[1], blocked_memory_ids=[],
                counts=dict(candidates=1, included=1, blocked=0), cache=dict(hit=True))


class CommonPackTests(unittest.TestCase):
    def test_old_routes_build_identical_single_cache_without_loading_role(self):
        packs = []
        with patch.object(memory, "require_user", return_value=USER), \
             patch.object(memory, "require_character", side_effect=AssertionError("role must not load")), \
             patch.object(memory, "get_or_build_memory_section", side_effect=lambda *a, **k: section()) as cache, \
             patch.object(memory, "fetch_reflections", return_value=[]):
            for old_id in ("study", "cooking", "shared"):
                packs.append(memory.get_or_build_character_memory_pack(Mock(), user_id="u", character_id=old_id))
            self.assertEqual(cache.call_count, 3)
            for call in cache.call_args_list:
                self.assertEqual(call.kwargs["section_key"], "shared")
                self.assertEqual(call.kwargs["max_section_chars"], 9120)
        self.assertEqual(packs[0], packs[1])
        self.assertEqual(packs[1], packs[2])
        self.assertEqual(packs[0]["character"]["character_id"], "shared")
        self.assertEqual(packs[0]["counts"]["included"], 1)
        self.assertEqual(packs[0]["counts"]["character_private"], 0)
        self.assertNotIn("switch_character", packs[0]["text"])
        self.assertNotIn("Character Prompt", packs[0]["text"])
        self.assertEqual(list(packs[0]["cache"]["sections"]), ["shared"])

    def test_unknown_character_alias_remains_invalid(self):
        with self.assertRaises(memory.CharacterNotFound):
            memory.get_or_build_character_memory_pack(Mock(), user_id="u", character_id="unknown")

    def test_all_legacy_fact_scopes_invalidate_only_common_cache(self):
        for scope, owner in (("shared", None), ("character_private", "study"), ("character_private", "cooking"), ("blocked", None)):
            self.assertEqual(memory.affected_memory_sections(Mock(), results=[
                {"fact": {"scope": scope, "owner_character_id": owner}}], active_character_id="study"), ["shared"])
        with patch.object(memory, "rebuild_memory_section_cache") as rebuild:
            self.assertEqual(memory.rebuild_all_memory_sections(Mock(), user_id="u"), ["shared"])
            rebuild.assert_called_once()

    def test_no_partial_fact_or_false_included_id_when_budget_tight(self):
        rows = [dict(memory_id=1, content="a" * 500), dict(memory_id=2, content="short")]
        selected = memory.select_memories_for_section(section_key="shared", memories=rows,
                                                     memory_limit=0, max_section_chars=80)
        self.assertEqual([r["memory_id"] for r in selected], [2])
        rendered = memory.render_memory_section(section_key="shared", memories=selected, max_section_chars=80)
        self.assertIn("short", rendered)
        self.assertNotIn("trimmed", rendered)

    def test_reflection_budget_counts_only_fully_rendered_items(self):
        pack = memory.compose_character_memory_pack(user=USER, character={}, shared_section=section(),
            private_section={}, reflections=[dict(summary="a"*2000), dict(summary="short insight")], max_prompt_chars=700)
        self.assertEqual(pack["counts"]["reflections"], 1)
        self.assertIn("short insight", pack["text"])
        self.assertLessEqual(len(pack["text"]), 700)
        self.assertIn("2026-12-01", pack["text"])

    def test_oversized_profile_fails_instead_of_silently_truncating_memories(self):
        with self.assertRaises(memory.MemoryPackTooLarge):
            memory.pack_section_char_limit(dict(USER, persona="x"*1000), 500)

    def test_previous_cache_format_is_not_reused(self):
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = None
        memory.read_memory_section_cache(conn, user_id="u", section_key="study", memory_limit=0, max_section_chars=9120)
        sql, params = conn.execute.call_args.args
        self.assertIn("build_mode = %s", sql)
        self.assertEqual(params, ("u", "shared", 0, 9120, "common_user_v1"))


@unittest.skipUnless(os.getenv("MINDMATE_TEST_DATABASE_URL"), "explicit TEMP-table DB check")
class CommonPackDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.conn = psycopg.connect(os.environ["MINDMATE_TEST_DATABASE_URL"], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.conn.execute("CREATE TEMP TABLE users (LIKE public.users INCLUDING DEFAULTS)")
        self.conn.execute("CREATE TEMP TABLE memory_facts (LIKE public.memory_facts INCLUDING DEFAULTS)")
        self.conn.execute("CREATE TEMP TABLE user_memory_sections (LIKE public.user_memory_sections INCLUDING ALL)")
        self.conn.execute("CREATE TEMP TABLE reflections (LIKE public.reflections INCLUDING DEFAULTS)")
        self.conn.execute("INSERT INTO users(user_id,user_name,robot_name,api_key) VALUES ('u','fixture','MindMate','fixture-u'),('other','other','other','fixture-other')")
        for mid, user, scope, owner, sensitivity, status in (
            (1,"u","shared",None,"normal","current"),
            (2,"u","character_private","study","normal","current"),
            (3,"u","character_private","cooking","normal","current"),
            (4,"other","shared",None,"normal","current"),
            (5,"u","blocked",None,"normal","current"),
            (6,"u","shared",None,"sensitive","current"),
            (7,"u","shared",None,"normal","outdated"),
        ):
            self.conn.execute("""INSERT INTO memory_facts(memory_id,user_id,content,summary_for_prompt,memory_type,
                scope,owner_character_id,sensitivity,validity_status,domain_tags)
                VALUES(%s,%s,%s,%s,'preference',%s,%s,%s,%s,ARRAY['fixture'])""",
                (mid,user,f"fixture {mid}",f"fixture {mid}",scope,owner,sensitivity,status))
        for rid, user, char, ids in ((1,"u","study",[2]),(2,"u","cooking",[1,3]),(3,"other",None,[4]),
                (4,"u",None,[5]),(5,"u",None,[6]),(6,"u",None,[7]),(7,"u",None,[4]),
                (8,"u",None,[999]),(9,"u",None,[])):
            self.conn.execute("INSERT INTO reflections(reflection_id,user_id,character_id,summary,source_memory_ids) VALUES(%s,%s,%s,%s,%s)",
                              (rid,user,char,f"reflection {rid}",ids))

    def test_combined_legacy_sources_one_cache_and_user_isolation(self):
        pack = memory.get_or_build_character_memory_pack(self.conn, user_id="u", character_id="study")
        self.assertEqual(set(pack["included_memory_ids"]), {1,2,3})
        self.assertEqual(pack["counts"]["reflections"], 2)
        self.assertNotIn("fixture 4", pack["text"])
        self.assertNotIn("reflection 3", pack["text"])
        for rid in range(4,10):
            self.assertNotIn(f"reflection {rid}", pack["text"])
        second = memory.get_or_build_character_memory_pack(self.conn, user_id="u", character_id="cooking")
        self.assertEqual(pack["text"], second["text"])
        self.assertTrue(second["cache"]["sections"]["shared"]["hit"])
        rows = self.conn.execute("SELECT user_id,section_key FROM user_memory_sections").fetchall()
        self.assertEqual(rows, [dict(user_id="u", section_key="shared")])

    def test_reflection_with_expired_or_deleted_source_is_excluded(self):
        self.conn.execute("UPDATE memory_facts SET valid_until=CURRENT_DATE WHERE memory_id=2")
        self.assertEqual([r["reflection_id"] for r in memory.fetch_reflections(
            self.conn, user_id="u", character_id="shared", reflection_limit=0)], [2])
        self.conn.execute("DELETE FROM memory_facts WHERE memory_id=3")
        self.assertEqual(memory.fetch_reflections(self.conn, user_id="u", character_id="shared", reflection_limit=0), [])


if __name__ == "__main__":
    unittest.main()
