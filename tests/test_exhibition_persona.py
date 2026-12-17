"""The public prompt varies only with the supplied profile, never a hidden user ID."""
import unittest
from src.session_prompt import build_instructions

class PublicPromptTests(unittest.TestCase):
    def test_account_id_cannot_activate_a_private_script(self):
        def render(userid):
            return build_instructions({"user": {"user_id": userid, "user_name": "테스트"}})
        self.assertEqual(render("demo_account"), render("another_fixture"))
        self.assertEqual(render("another_fixture"), render("fixture_user"))

    def test_empty_context(self):
        self.assertEqual(build_instructions({}), build_instructions(None))
        self.assertNotIn("_OWNER_PRESENTATION_INSTRUCTIONS", build_instructions(None)[0])
