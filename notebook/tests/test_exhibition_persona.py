"""Exhibition profiles must not inherit the owner's personal presentation script."""
import unittest

from src.session_prompt import build_instructions


SCRIPT = """나는 네 말을 흘려듣지 않는 로봇, 마인드메이트야.
지난번에 네가 캡스톤 발표 준비한다고 했던 것도 기억하고 있지.
다른 챗봇이 매번 첫 만남이라면, 나는 지난 대화의 다음 장면을 오늘 이어가는 로봇이야.
쉽게 말하면, 기억력 좋은 대화 상대가 라즈베리파이 몸을 얻은 거지."""


class ExhibitionPersonaTests(unittest.TestCase):
    def test_exhibition_uses_db_name_and_persona_without_owner_history(self):
        persona = '고객님께 존댓말로 핵심부터 자신 있게 설명한다.'
        context = dict(user=dict(user_id='exhibition_demo', user_name='고객님',
                                 robot_name='마인드 메이트', persona=persona),
                       text='전시용 기억팩')
        instructions, location = build_instructions(context)
        self.assertIn("당신은 '마인드 메이트'입니다. 사용자 '고객님'", instructions)
        self.assertIn(persona, instructions)
        self.assertIn('전시용 기억팩', instructions)
        self.assertNotIn('캡스톤 발표 준비', instructions)
        self.assertNotIn('[발표 시연에서 마인드메이트 설명]', instructions)
        self.assertIn('사용자 페르소나에 지정된 반말 또는 존댓말을 유지', instructions)
        self.assertIn('반드시 end_session 툴을 먼저 호출', instructions)
        self.assertIn('list_tasks, recall_memory, list_diaries', instructions)
        self.assertIsNone(location)

    def test_original_owner_keeps_exact_presentation_script(self):
        instructions, _ = build_instructions(dict(user=dict(user_id='demo-presenter')))
        self.assertEqual(instructions.count(SCRIPT), 1)
        self.assertIn('아래 네 문장만 그대로 말한다.', instructions)

    def test_other_users_missing_identity_and_fallback_never_get_owner_script(self):
        for context in (None, {}, dict(user={}), dict(user=dict(user_name='demo-presenter')),
                        dict(user=dict(user_id='other')), dict(text='일반 기억팩')):
            with self.subTest(context=context):
                instructions, _ = build_instructions(context)
                self.assertNotIn('캡스톤 발표 준비', instructions)
                self.assertNotIn(SCRIPT, instructions)
                self.assertIn('[대화 말투와 흐름]', instructions)


if __name__ == '__main__':
    unittest.main()
