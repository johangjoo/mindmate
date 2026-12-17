"""Authoritative schedule lookup tests; all server requests are mocked."""
import unittest
from unittest.mock import call, patch
from urllib.error import HTTPError, URLError

from src import tools


STALE_FACT = {
    'memory_type': 'task', 'selection_status': 'selected',
    'event_time': '2026-12-02', 'summary_for_prompt': 'superseded dated memory',
}
GENERAL_FACT = {
    'memory_type': 'task', 'selection_status': 'candidate',
    'event_time': None, 'summary_for_prompt': 'undated general work',
}


def current_task(title='current appointment', **changes):
    return dict({
        'task_id': 'synthetic-task', 'revision': 3, 'title': title,
        'due_date': '2026-12-03', 'due_time': '09:00', 'status': 'pending',
        'time_precision': 'minute', 'needs_clarification': False,
        'source_quote': 'synthetic private quotation',
    }, **changes)


class TaskQueryContractTests(unittest.TestCase):
    def setUp(self):
        configuration = patch.multiple(
            tools, _MEMORY_SERVER_URL='https://example.invalid',
            _MEMORY_USER_ID='synthetic-account', _MEMORY_CHARACTER_ID='study',
        )
        configuration.start()
        self.addCleanup(configuration.stop)

    def test_empty_current_list_never_resurrects_dated_fact(self):
        for mode in ('priority', 'all'):
            with self.subTest(mode=mode), patch.object(
                tools, '_memory_get', side_effect=[[], [STALE_FACT, GENERAL_FACT]],
            ) as get:
                result = tools.list_tasks(response_mode=mode)
            self.assertTrue(result['ok'])
            self.assertEqual(result['future_task_count'], 0)
            self.assertEqual(result['general_tasks'], [{'content': GENERAL_FACT['summary_for_prompt']}])
            self.assertNotIn(STALE_FACT['summary_for_prompt'], str(result))
            self.assertEqual(result['tasks' if mode == 'all' else 'remembered_tasks'], [])
            self.assertEqual(result['future_tasks' if mode == 'all' else 'priority_tasks'], [])
            self.assertEqual(get.call_count, 2)

    def test_nonempty_current_list_is_authoritative_and_keeps_revision(self):
        rows = [current_task('later'), current_task('nearest', due_date='2026-12-02', revision=4)]
        for mode in ('priority', 'all'):
            with self.subTest(mode=mode), patch.object(
                tools, '_memory_get', side_effect=[rows, [STALE_FACT, GENERAL_FACT]],
            ):
                result = tools.list_tasks(response_mode=mode)
            displayed = result['future_tasks' if mode == 'all' else 'priority_tasks']
            self.assertTrue(result['ok'])
            self.assertEqual(displayed[0]['title'], 'nearest')
            self.assertEqual(displayed[0]['task_id'], 'synthetic-task')
            self.assertEqual(displayed[0]['revision'], 4)
            self.assertEqual(len(displayed), 2 if mode == 'all' else 1)
            self.assertNotIn(STALE_FACT['summary_for_prompt'], str(result))
            self.assertNotIn('source_quote', str(result))
            if mode == 'priority':
                self.assertEqual(result['general_tasks'], [])

    def test_date_filter_skips_general_memory_request(self):
        with patch.object(tools, '_memory_get', return_value=[]) as get:
            result = tools.list_tasks(task_date='2026-12-02', response_mode='all')
        self.assertTrue(result['ok'])
        self.assertEqual(result['general_tasks'], [])
        get.assert_called_once_with(
            '/users/synthetic-account/future-tasks', {'limit': 100, 'task_date': '2026-12-02'},
        )

    def test_cancelled_completed_and_other_statuses_are_not_current(self):
        rows = [current_task('keep')]
        rows += [current_task('exclude-'+status, status=status)
                 for status in ('cancelled', 'completed', 'unknown')]
        for mode in ('priority', 'all'):
            with self.subTest(mode=mode), patch.object(tools, '_memory_get', side_effect=[rows, []]):
                result = tools.list_tasks(response_mode=mode)
            displayed = result['future_tasks' if mode == 'all' else 'priority_tasks']
            self.assertEqual([item['title'] for item in displayed], ['keep'])
            self.assertEqual(result['future_task_count'], 1)
            self.assertEqual(result['task_count' if mode == 'all' else 'total_count'],
                             0 if mode == 'all' else 1)

    def test_invalid_current_response_fails_before_any_fact_fallback(self):
        for invalid in (None, {}, [None], [current_task(), 'bad-row']):
            with self.subTest(invalid=invalid), patch.object(tools, '_memory_get', return_value=invalid) as get:
                result = tools.list_tasks()
            self.assertFalse(result['ok'])
            self.assertEqual(result['message'], 'current schedule response is invalid')
            self.assertEqual(get.call_count, 1)

    def test_general_memory_failure_keeps_successful_current_lookup(self):
        failures = [HTTPError('https://example.invalid', 503, 'unavailable', {}, None),
                    URLError('unavailable'), {'invalid': 'object'}]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__), patch.object(
                tools, '_memory_get', side_effect=[[current_task()], failure],
            ) as get:
                result = tools.list_tasks()
            self.assertTrue(result['ok'])
            self.assertFalse(result['general_tasks_available'])
            self.assertEqual(result['priority_tasks'][0]['title'], 'current appointment')
            self.assertEqual(result['general_tasks'], [])
            self.assertEqual(get.call_args_list, [
                call('/users/synthetic-account/future-tasks', {'limit': 100}),
                call('/users/synthetic-account/facts', {'include_expired': 'false'}),
            ])

    def test_failed_current_lookup_never_queries_facts(self):
        failures = [HTTPError('https://example.invalid', 503, 'unavailable', {}, None),
                    URLError('unavailable')]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__), patch.object(
                tools, '_memory_get', side_effect=failure,
            ) as get:
                result = tools.list_tasks()
            self.assertFalse(result['ok'])
            self.assertEqual(get.call_count, 1)
            self.assertNotIn('remembered_tasks', result)

    def test_limit_flag_survives_cancellation_filtering(self):
        rows = [current_task(status='cancelled') for _ in range(100)]
        with patch.object(tools, '_memory_get', side_effect=[rows, []]):
            result = tools.list_tasks(response_mode='all')
        self.assertTrue(result['ok'])
        self.assertEqual(result['future_tasks'], [])
        self.assertTrue(result['schedule_list_may_be_truncated'])


if __name__ == '__main__':
    unittest.main()
