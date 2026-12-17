from datetime import date
import unittest

from eval.longmind_context import reader_messages


class ReaderContextTests(unittest.TestCase):
    def session(self, index=2):
        return {'session_index':index,'session_id':f'S{index}','session_date':'2026-09-12',
                'turns':[{'turn_id':'T1','role':'user','text':'약을 먹고 있어'},
                         {'turn_id':'T2','role':'assistant','text':'이후 확인 답변'}]}

    def build(self, **changes):
        args=dict(memory_pack='저장된 기억', pending_sessions=[self.session()], question='현재 상태?',
                  as_of=date(2026,9,12),processed_through=1,visible_through=2)
        return reader_messages(**(args | changes))

    def test_cutoff_before_assistant_and_question_not_in_context(self):
        messages=self.build(last_visible_turn_id='T1')
        self.assertIn('약을 먹고 있어',messages[1]['content'])
        self.assertNotIn('이후 확인 답변',messages[1]['content'])
        self.assertNotIn('현재 상태?',messages[1]['content'])

    def test_pack_only_after_flush(self):
        messages=self.build(pending_sessions=[],processed_through=2)
        self.assertNotIn('pending_dialogue',messages[1]['content'])

    def test_old_raw_future_and_missing_cutoff_rejected(self):
        for changes in [dict(pending_sessions=[self.session(1)]),
                        dict(as_of=date(2026,9,11)),dict(last_visible_turn_id='missing'),
                        dict(pending_sessions=[])]:
            with self.subTest(changes=changes),self.assertRaises(ValueError): self.build(**changes)
