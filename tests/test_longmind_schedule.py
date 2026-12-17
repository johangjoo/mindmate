import unittest
from eval.longmind_schedule import build_schedule


def fixture():
    sessions=[{'session_index':i} for i in range(1,11)]
    questions=[dict(question_id=f'Q{i}',after_session=i,phase='checkpoint',question=f'fact {i}',expected_answer=f'value {i}') for i in range(1,11)]
    questions.append(dict(question_id='F',after_session=10,phase='final_flush',question='fact 10',expected_answer='value 10',paired_question_id='Q10'))
    questions.append(dict(question_id='M',after_session=5,phase='in_session',question='latest?',expected_answer='new',after_turn_id='S05-T001'))
    return sessions,questions


class ScheduleTests(unittest.TestCase):
    def test_every_actual_save_has_before_and_after(self):
        for period,counts in [(1,(10,21)),(3,(4,15)),(5,(2,13))]:
            plan=build_schedule(*fixture(),period)
            self.assertEqual((plan['consolidation_runs'],plan['evaluation_calls']),counts)
            self.assertEqual(len(plan['pairs']),counts[0])
            rows={e['event_id']:e for e in plan['events']}
            for pair in plan['pairs']:
                before,after=rows[pair['before']],rows[pair['after']]
                self.assertLess(before['processed_through'],before['visible_through'])
                self.assertEqual(after['processed_through'],after['visible_through'])
                self.assertFalse(before['writeback']);self.assertFalse(after['tools_enabled'])

    def test_final_noop_reuses_and_midpoint_has_no_future(self):
        for period in (1,3,5):
            plan=build_schedule(*fixture(),period)
            self.assertEqual(sum(e['action']=='reuse_answer' for e in plan['events']),0 if period==3 else 1)
            mid=next(e for e in plan['events'] if e.get('phase')=='in_session')
            self.assertEqual(mid['processed_through'],{1:4,3:3,5:0}[period])
            self.assertEqual(mid['after_turn_id'],'S05-T001')

    def test_reject_changed_final_question(self):
        s,q=fixture();q[-2]['question']='different'
        with self.assertRaises(ValueError):build_schedule(s,q,3)
