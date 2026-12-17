"""Instructions are based only on the supplied synthetic profile and current mode."""
import unittest

from src.session_prompt import build_instructions


class ExhibitionPersonaTests(unittest.TestCase):
    def test_exhibition_uses_db_name_and_persona_without_owner_history(self):
        persona = '고객님께 존댓말로 핵심부터 자신 있게 설명한다.'
        context = dict(user=dict(user_id='synthetic-exhibit', user_name='고객님',
                                 robot_name='예시 로봇', persona=persona),
                       text='전시용 기억팩')
        instructions, location = build_instructions(context)
        self.assertIn("당신은 '예시 로봇'입니다. 사용자 '고객님'", instructions)
        self.assertIn(persona, instructions)
        self.assertIn('전시용 기억팩', instructions)
        self.assertIn('사용자 페르소나에 지정된 반말 또는 존댓말을 유지', instructions)
        self.assertIn('반드시 end_session 툴을 먼저 호출', instructions)
        self.assertIn('list_tasks, recall_memory, list_diaries', instructions)
        self.assertIsNone(location)

    def test_account_id_never_selects_additional_instructions(self):
        def instructions(uid):
            return build_instructions(dict(user=dict(user_id=uid), text="synthetic"))[0]

        self.assertEqual(instructions('synthetic-exhibit'), instructions('another-demo'))
        self.assertEqual(instructions('synthetic-exhibit'), instructions(None))
