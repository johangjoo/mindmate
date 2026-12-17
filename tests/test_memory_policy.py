from datetime import date, timedelta
import unittest
from unittest.mock import Mock, patch

from server.memory_policy import apply_memory_policy, decide_memory


def fact(mid=1, **changes):
    row = dict(memory_id=mid, user_id="u", scope="shared", importance=3,
               confidence=1, validity_status="current", sensitivity="normal",
               event_time=date(2026, 12, 1), valid_until=None, domain_tags=[])
    row.update(changes)
    return row


class CommonPolicyTests(unittest.TestCase):
    def allow(self, rows, **kwargs):
        return apply_memory_policy(Mock(), user_id="u", active_character_id="study",
                                   memories=rows, **kwargs)

    def test_legacy_private_topics_share_same_ranking_and_ignore_role_filters(self):
        shared = fact()
        private = fact(2, scope="character_private", owner_character_id="cooking",
                       domain_tags=["cooking"])
        allowed = self.allow([shared, private], character={"blocked_domains": ["cooking"],
                                                           "allowed_domains": ["study"]})
        self.assertEqual({x["memory_id"] for x in allowed}, {1, 2})
        self.assertEqual(allowed[0]["policy_score"], allowed[1]["policy_score"])

    def test_blocked_sensitive_outdated_and_expired_are_not_promoted(self):
        today = date(2026, 12, 1)
        rows = [fact(1), fact(2, scope="blocked"), fact(3, sensitivity="sensitive"),
                fact(4, validity_status="outdated"), fact(5, valid_until=today),
                fact(6, valid_until=today + timedelta(days=1))]
        with patch("server.memory_policy.server_today", return_value=today):
            self.assertEqual({r["memory_id"] for r in self.allow(rows)}, {1, 6})

    def test_other_user_is_rejected_even_if_caller_supplies_the_row(self):
        self.assertEqual([r["memory_id"] for r in self.allow([fact(), fact(2, user_id="other")])], [1])

    def test_sensitive_explicit_option_does_not_override_blocked_scope(self):
        self.assertEqual([r["memory_id"] for r in self.allow(
            [fact(1, sensitivity="sensitive"), fact(2, scope="blocked")], allow_sensitive=True)], [1])

    def test_unknown_scope_fails_closed(self):
        decision = decide_memory(fact(scope="unexpected"), active_character_id="shared",
                                 allowed_domains=set(), blocked_domains=set())
        self.assertEqual(decision["decision"], "block")

    def test_expired_history_needs_separate_explicit_allowance(self):
        expired = fact(valid_until=date(2026, 1, 1))
        self.assertEqual(self.allow([expired], allow_sensitive=True), [])
        self.assertEqual([r["memory_id"] for r in self.allow([expired], allow_expired=True)], [1])


if __name__ == "__main__":
    unittest.main()
