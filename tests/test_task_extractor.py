"""Task-only inference contracts. Synthetic inputs, no network or database."""
from datetime import date, datetime, time, timezone
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from server import task_extractor as extractor


NOW = datetime(2026, 12, 1, 3, tzinfo=timezone.utc)


def session(text='내일 오전 9시에 병원 예약이 있어', **changes):
    return dict(session_id='synthetic-session', user_id='synthetic-user',
        session_date=date(2026, 12, 1), transcript=[dict(role='user', text=text)]) | changes


def existing(**changes):
    return dict(task_id=12, revision=2, user_id='synthetic-user', title='병원 예약',
        due_date=date(2026, 12, 2), due_time=time(9), time_precision='hour',
        status='pending', timezone='Asia/Seoul') | changes


def create(text='내일 오전 9시에 병원 예약이 있어', **changes):
    return dict(action='create', title='병원 예약', due_date='2026-12-02', due_time='09:00',
        time_precision='hour', source_turn_index=0, source_quote=text) | changes


def edit(text, action='update', **changes):
    result = dict(action=action, target_task_id=12, expected_revision=2,
                  source_turn_index=0, source_quote=text)
    if action == 'update':
        result.update(title='병원 예약', due_date='2026-12-02', due_time='09:00', time_precision='hour')
    return result | changes


def validate(operations, s=None, tasks=None):
    return extractor.validate_task_changes({'operations':operations}, s or session(), tasks or [], now=NOW)


def client(content, finish='stop', refusal=None):
    response=SimpleNamespace(model='gpt-5.4-mini', usage=SimpleNamespace(prompt_tokens=100, completion_tokens=12),
        choices=[SimpleNamespace(finish_reason=finish,
            message=SimpleNamespace(content=content, refusal=refusal))])
    result=Mock()
    result.with_options.return_value.chat.completions.create.return_value=response
    return result


class TaskChangeValidationTests(unittest.TestCase):
    def correction(self, first='내일 오전 9시에 병원 예약이 있어', final='그 예약 오전 10시로 바뀌었어'):
        s=session(transcript=[dict(role='user',text=first), dict(role='assistant',text='알겠어.'),
                              dict(role='user',text=final)])
        op=create(final,source_turn_index=2,due_time='10:00',
                  supporting_evidence=[dict(source_turn_index=0,source_quote=first)])
        return s,op

    def test_same_session_new_schedule_uses_final_clock_and_real_final_provenance(self):
        s,op=self.correction()
        result=validate([op],s)[0]
        self.assertEqual(result,op)
        normalized=extractor.normalize_task_change(result,s,now=NOW)
        self.assertEqual(normalized['due_time'],time(10))
        self.assertEqual(normalized['due_date'],date(2026,12,2))
        self.assertEqual(normalized['source_turn_index'],2)
        self.assertEqual(normalized['source_quote'],op['source_quote'])
        self.assertEqual(normalized['scheduled_at'].hour,10)
        self.assertFalse(normalized['needs_clarification'])
        self.assertEqual(len(normalized['source_key']),64)
        self.assertEqual(normalized,extractor.normalize_task_change(result,s,now=NOW))

    def test_same_session_correction_cannot_keep_old_clock(self):
        s,op=self.correction()
        for changes in ({'due_time':'09:00'}, {'due_time':None,'time_precision':'date'}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                validate([op|changes],s)

    def test_same_session_date_correction_preserves_original_explicit_clock(self):
        s,op=self.correction(final='그 병원 예약 모레로 바뀌었어')
        op.update(due_date='2026-12-03',due_time='09:00')
        result=validate([op],s)[0]
        self.assertEqual((result['due_date'],result['due_time']),('2026-12-03','09:00'))

    def test_same_session_later_ambiguous_clock_cannot_inherit_old_clock(self):
        s,op=self.correction(final='그 예약 3시로 바뀌었어')
        with self.assertRaises(ValueError):
            validate([op|{'due_time':'09:00'}],s)
        result=validate([op|{'due_time':None,'time_precision':'date'}],s)[0]
        self.assertIsNone(result['due_time'])

    def test_supporting_date_can_be_used_when_final_user_explicitly_clears_clock(self):
        s,op=self.correction(final='그 병원 예약 시간은 미정으로 해줘')
        result=validate([op|{'due_time':None,'time_precision':'date'}],s)[0]
        self.assertIsNone(result['due_time'])

    def test_supporting_assistant_fabricated_later_duplicate_and_excess_evidence_reject(self):
        s,op=self.correction()
        cases=[
            [dict(source_turn_index=1,source_quote='알겠어.')],
            [dict(source_turn_index=0,source_quote='내일 병원 예약')],
            [dict(source_turn_index=2,source_quote=op['source_quote'])],
            op['supporting_evidence']*2,
            op['supporting_evidence']*5,
            [dict(source_turn_index=True,source_quote='알겠어.')],
        ]
        for support in cases:
            with self.subTest(support=support),self.assertRaises(ValueError):
                validate([op|{'supporting_evidence':support}],s)

    def test_supporting_evidence_cannot_invent_a_date_or_borrow_unrelated_appointment(self):
        for first in ('오전 9시에 병원 예약이 있어', '내일 오전 9시에 영화 예약이 있어',
                      '내일 오전 9시에 병원 예약 취소됐어'):
            with self.subTest(first=first),self.assertRaises(ValueError):
                s,op=self.correction(first=first)
                validate([op],s)

    def test_generic_reference_cannot_jump_over_another_appointment(self):
        s,op=self.correction()
        s['transcript'][1]=dict(role='user',text='모레 오후 3시에 영화 예약도 있어')
        with self.assertRaisesRegex(ValueError,'intervening'):
            validate([op],s)
        # Naming the event explicitly removes the ambiguous "that" reference.
        s['transcript'][2]['text']='병원 예약 오전 10시로 바뀌었어'
        op['source_quote']=s['transcript'][2]['text']
        self.assertEqual(validate([op],s)[0]['due_time'],'10:00')

    def test_multiple_supporting_turns_take_latest_date_and_clock(self):
        texts=['내일 오전 9시에 병원 예약이 있어','그 병원 예약 모레로 바뀌었어',
               '그 예약 오전 10시로 바뀌었어']
        s=session(transcript=[dict(role='user',text=t) for t in texts])
        op=create(texts[2],source_turn_index=2,due_date='2026-12-03',due_time='10:00',
                  supporting_evidence=[dict(source_turn_index=i,source_quote=texts[i]) for i in (1,0)])
        result=validate([op],s)[0]
        self.assertEqual([e['source_turn_index'] for e in result['supporting_evidence']],[0,1])
        self.assertEqual(result['due_date'],'2026-12-03')
        with self.assertRaisesRegex(ValueError,'Relative task date'):
            validate([op|{'due_date':'2026-12-02'}],s)

    def test_latest_cited_clock_survives_a_later_date_only_correction(self):
        texts=['내일 오전 9시에 병원 예약이 있어','그 병원 예약 오전 10시로 바뀌었어',
               '그 예약 모레로 바뀌었어']
        s=session(transcript=[dict(role='user',text=t) for t in texts])
        op=create(texts[2],source_turn_index=2,due_date='2026-12-03',due_time='10:00',
                  supporting_evidence=[dict(source_turn_index=i,source_quote=texts[i]) for i in (0,1)])
        self.assertEqual(validate([op],s)[0]['due_time'],'10:00')
        with self.assertRaisesRegex(ValueError,'Latest clock'):
            validate([op|{'due_time':'09:00'}],s)

    def test_week_date_and_later_clock_keep_original_week_and_explicit_clock(self):
        s,op=self.correction(first='다음 주까지 병원 예약 서류를 제출해야 해',
                             final='그 병원 예약 서류는 오전 열 시까지 제출할게')
        op.update(title='병원 예약 서류 제출',due_date='2026-12-13')
        normalized=extractor.normalize_task_change(validate([op],s)[0],s,now=NOW)
        self.assertEqual((normalized['due_date'],normalized['due_time']),(date(2026,12,13),time(10)))

    def test_existing_schedule_update_can_use_earlier_same_session_date_change(self):
        texts=['그 병원 예약 모레로 바뀌었어','그 예약 오전 10시로 바뀌었어']
        s=session(transcript=[dict(role='user',text=t) for t in texts])
        op=edit(texts[1],source_turn_index=1,due_date='2026-12-03',due_time='10:00',
                supporting_evidence=[dict(source_turn_index=0,source_quote=texts[0])])
        self.assertEqual(validate([op],s,[existing()])[0]['due_date'],'2026-12-03')

    def test_cancel_does_not_accept_supporting_fields(self):
        text='그 병원 예약 취소됐어'
        with self.assertRaises(ValueError):
            validate([edit(text,'cancel',supporting_evidence=[])],session(text),[existing()])

    def test_exact_new_appointment_and_original_session_date(self):
        result=validate([create()])
        self.assertEqual(result,[create()])
        with self.assertRaisesRegex(ValueError,'Relative task date'):
            validate([create(due_date='2026-12-03')])

    def test_date_only_remains_without_alarm_clock(self):
        text='내일 병원 예약이 있어'
        result=validate([create(text,due_time=None,time_precision='date')],session(text))
        self.assertIsNone(result[0]['due_time'])
        with self.assertRaisesRegex(ValueError,'clock evidence'):
            validate([create(text)],session(text))

    def test_ambiguous_3_clock_cannot_be_invented(self):
        text='내일 3시에 병원 예약이 있어'
        validate([create(text,due_time=None,time_precision='date')],session(text))
        for clock in ('03:00','15:00'):
            with self.subTest(clock=clock),self.assertRaises(ValueError):
                validate([create(text,due_time=clock)],session(text))

    def test_explicit_korean_clock_precision(self):
        for text,clock,precision in [
            ('내일 오후 세 시 반에 병원 예약이 있어','15:30','minute'),
            ('내일 오전 아홉 시에 병원 예약이 있어','09:00','hour'),
            ('내일 정오에 병원 예약이 있어','12:00','hour'),
            ('내일 오후 3:30에 병원 예약이 있어','15:30','minute'),
            ('내일 14:15에 병원 예약이 있어','14:15','minute')]:
            with self.subTest(text=text):
                result=validate([create(text,due_time=clock,time_precision=precision)],session(text))
                self.assertEqual(result[0]['due_time'],clock)
        text='내일 오후 3:30에 병원 예약이 있어'
        with self.assertRaises(ValueError):
            validate([create(text,due_time='03:30',time_precision='minute')],session(text))

    def test_week_deadline_uses_original_day_and_default_clock(self):
        text='다음 주까지 발표 자료를 제출할래'
        result=validate([create(text,title='발표 자료 제출',due_date='2026-12-13',
                               due_time=None,time_precision='date')],session(text))
        self.assertEqual((result[0]['due_date'],result[0]['due_time']),('2026-12-13','23:59'))

    def test_no_calendar_or_elapsed_clock_is_not_a_new_task(self):
        for text in ('오후 3시에 운동할래','10분 뒤 알림 줘'):
            with self.subTest(text=text),self.assertRaises(ValueError):
                validate([create(text)],session(text))

    def test_past_task_is_rejected(self):
        text='2026년 11월 30일 오전 9시에 병원 예약이 있어'
        with self.assertRaisesRegex(ValueError,'Past'):
            validate([create(text,due_date='2026-11-30')],session(text))

    def test_negative_or_questioned_create_is_rejected(self):
        for text in ('내일 오전 9시 병원 예약 취소됐어','내일 오전 9시에 병원 안 갈래',
                     '내일 오전 9시에 병원 갈까?'):
            with self.subTest(text=text),self.assertRaises(ValueError):
                validate([create(text)],session(text))

    def test_cancellation_activity_can_be_an_actual_future_task(self):
        text='내일 오전 9시에 계약 취소 신청해야 해'
        result=validate([create(text,title='계약 취소 신청')],session(text))
        self.assertEqual(result[0]['title'],'계약 취소 신청')

    def test_assistant_suggestion_or_fabricated_quote_cannot_be_evidence(self):
        with self.assertRaisesRegex(ValueError,'user utterance'):
            validate([create()],session(transcript=[dict(role='assistant',text=create()['source_quote'])]))
        with self.assertRaises(ValueError):
            validate([create(source_quote='내일 오후 5시에 예약이 있어')])

    def test_unknown_target_stale_revision_and_boolean_ids(self):
        text='병원 예약 취소됐어'
        for change in ({'target_task_id':99},{'target_task_id':True},
                       {'expected_revision':0},{'expected_revision':True}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                validate([edit(text,'cancel',**change)],session(text),[existing()])

    def test_cancel_and_complete_do_not_need_date_words(self):
        for action,text in [('cancel','그 병원 예약 취소됐어'),('complete','그 병원 진료 끝났어')]:
            with self.subTest(action=action):
                result=validate([edit(text,action)],session(text),[existing()])
                self.assertEqual(result[0]['action'],action)

    def test_past_pending_can_be_marked_complete(self):
        text='그 병원 진료 끝났어'
        result=validate([edit(text,'complete')],session(text),[existing(due_date=date(2026,11,30))])
        self.assertEqual(result[0]['action'],'complete')

    def test_finished_or_deleted_target_is_never_automatically_reopened(self):
        text='그 병원 예약 모레로 바뀌었어'
        for changes in ({'status':'completed'},{'status':'cancelled'},{'deleted':True}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                validate([edit(text,due_date='2026-12-03')],session(text),[existing(**changes)])

    def test_changed_day_preserves_old_clock(self):
        text='그 병원 예약 모레로 바뀌었어'
        result=validate([edit(text,due_date='2026-12-03')],session(text),[existing()])
        self.assertEqual((result[0]['due_date'],result[0]['due_time']),('2026-12-03','09:00'))
        with self.assertRaisesRegex(ValueError,'erase an inherited clock'):
            validate([edit(text,due_date='2026-12-03',due_time=None,time_precision='date')],session(text),[existing()])

    def test_changed_clock_does_not_require_date_repetition(self):
        text='그 병원 예약 오후 3시로 바꿔 줘'
        result=validate([edit(text,due_time='15:00')],session(text),[existing()])
        self.assertEqual(result[0]['due_date'],'2026-12-02')
        with self.assertRaisesRegex(ValueError,'changed clock'):
            validate([edit(text,due_time='16:00')],session(text),[existing()])

    def test_explicit_unspecified_time_can_clear_clock(self):
        text='그 병원 예약 시간은 미정으로 해 줘'
        result=validate([edit(text,due_time=None,time_precision='date')],session(text),[existing()])
        self.assertIsNone(result[0]['due_time'])

    def test_unknown_date_cannot_be_changed_with_only_title_evidence(self):
        text='그 병원 예약 이름을 치과 예약으로 바꿔 줘'
        with self.assertRaisesRegex(ValueError,'calendar evidence'):
            validate([edit(text,title='치과 예약',due_date='2026-12-03')],session(text),[existing()])

    def test_exact_existing_occurrence_reaches_processor_as_a_noop_candidate(self):
        for changes in ({},{'status':'cancelled'},{'status':'completed'},{'deleted':True}):
            with self.subTest(changes=changes):
                # The DB processor is authoritative: it logs a duplicate receipt
                # without inserting/reopening, so a repeated mention can finish.
                self.assertEqual(validate([create()],tasks=[existing(**changes)]),[create()])

    def test_denied_or_questioned_mutations_are_not_executable(self):
        for action,text in [('cancel','그 병원 예약 취소하지 마'),('cancel','그 병원 예약 취소할까?'),
                            ('cancel','그 병원 예약 취소 안 됐어'),('complete','그 병원 진료 아직 안 끝났어'),
                            ('complete','그 병원 진료 끝나지 않았어'),('update','그 병원 예약 바꾸지 마')]:
            with self.subTest(action=action,text=text),self.assertRaisesRegex(ValueError,'denied or questioned'):
                validate([edit(text,action)],session(text),[existing()])

    def test_one_final_mutation_per_task_and_no_duplicate_creations(self):
        text='그 병원 예약 취소됐어'
        with self.assertRaises(ValueError):
            validate([edit(text,'cancel'),edit(text,'complete')],session(text),[existing()])
        with self.assertRaisesRegex(ValueError,'Duplicate task creation'):
            validate([create(),create()])

    def test_strict_top_level_fields_operation_fields_and_wire_types(self):
        for data in ({},{'operations':None},{'operations':[],'facts':[]},{'operations':[create(extra=True)]},
                     {'operations':[create(source_turn_index=True)]},
                     {'operations':[create(due_time='9:00')]},
                     {'operations':[create(due_date=date(2026,12,2))]},
                     {'operations':[create(time_precision='date')]}):
            with self.subTest(data=data),self.assertRaises(ValueError):
                extractor.validate_task_changes(data,session(),[],now=NOW)

    def test_whole_response_validation_does_not_return_partial_success(self):
        with self.assertRaises(ValueError):
            validate([create(),create(title='different',source_turn_index=99)])

    def test_context_owner_and_unique_ids_are_validated(self):
        for tasks in ([existing(user_id='other')],[existing(),existing()]):
            with self.subTest(tasks=tasks),self.assertRaises(ValueError):
                validate([],tasks=tasks)


class TaskChangeRequestTests(unittest.TestCase):
    def test_empty_user_input_never_calls_a_model(self):
        with patch('server.memory.get_client',side_effect=AssertionError('no model')):
            self.assertEqual(extractor.extract_task_changes(session(transcript=[]),[]),[])

    def test_task_only_single_call_with_bound_budget_and_known_terminal_tasks(self):
        fake=client('{"operations":[]}')
        with patch('server.memory.get_client',return_value=fake),self.assertLogs(extractor.logger,level='INFO') as log:
            result=extractor.extract_task_changes(session(),[existing(status='cancelled',deleted=True,
                origin_session_date=date(2026,11,28),_event_date=date(2026,11,30))])
        self.assertEqual(result,[])
        fake.with_options.assert_called_once_with(timeout=180.0,max_retries=0)
        create_mock=fake.with_options.return_value.chat.completions.create
        create_mock.assert_called_once()
        kwargs=create_mock.call_args.kwargs
        self.assertEqual(kwargs['reasoning_effort'],'low')
        self.assertEqual(kwargs['max_completion_tokens'],8192)
        payload=json.loads(kwargs['messages'][1]['content'])
        self.assertEqual(payload['existing_tasks'][0]['deleted'],True)
        self.assertEqual(payload['existing_tasks'][0]['source_session_date'],'2026-11-28')
        self.assertEqual(payload['existing_tasks'][0]['last_source_session_date'],'2026-11-30')
        self.assertEqual(payload['dialogue'][0]['text'],session()['transcript'][0]['text'])
        self.assertNotIn('facts',payload)
        self.assertIn('input=100 output=12',log.output[0])

    def test_malformed_duplicate_nonfinite_refusal_and_incomplete_reject(self):
        cases=[client('bad'),client('{"operations":[],"operations":[]}'),
               client('{"operations":NaN}'),client('{"operations":[]}',finish='length'),
               client('{"operations":[]}',refusal='no')]
        for fake in cases:
            with self.subTest(fake=fake),patch('server.memory.get_client',return_value=fake),self.assertRaises(ValueError):
                extractor.extract_task_changes(session(),[])

    def test_input_is_never_silently_truncated(self):
        with patch.object(extractor,'MAX_INPUT_BYTES',10), \
             patch('server.memory.get_client',side_effect=AssertionError('no model')),self.assertRaises(ValueError):
            extractor.extract_task_changes(session(),[])
        with patch.object(extractor,'MAX_EXISTING_TASKS',0),self.assertRaises(ValueError):
            extractor.extract_task_changes(session(),[existing()])


if __name__=='__main__':
    unittest.main()
