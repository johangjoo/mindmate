"""Pure T111 receipt cases. No app, network, disk, model or device calls."""
from copy import deepcopy
import json
import unittest

from pc_test_app.memory_status import (
    initial_status, normalize_processing_error, normalize_result,
    recover_task_status, saving_status,
)


SESSION = '11111111-1111-4111-8111-111111111111'
OTHER = '22222222-2222-4222-8222-222222222222'
COUNTS = dict(created=1, updated=0, cancelled=2, completed=0, duplicates=0, stale=0)
_MISSING = object()


def task_receipt(session_id=SESSION, **overrides):
    row = dict(status='done', processed=True, session_id=session_id, result=dict(COUNTS))
    row.update(overrides)
    return row


def processing(*rows, status='done'):
    value = dict(status=status, remaining=1 if status == 'remaining' else 0, processed=list(rows))
    if all(isinstance(row.get('result'), dict) and
           all(type(row['result'].get(key)) is int and row['result'][key] >= 0 for key in COUNTS)
           for row in rows):
        value['counts'] = {key: sum(row['result'][key] for row in rows) for key in COUNTS}
    return value


def receipt(tasks=None, *, status='waiting', pending_count=1, enqueued=True):
    return dict(session_id=SESSION, memory_queue=dict(enqueued=enqueued),
                extract_result=dict(status=status, pending_count=pending_count,
                                    task_processing=tasks))


def session_status(status='done', session_id=SESSION, result=_MISSING, processed_at=_MISSING):
    if result is _MISSING:
        result = dict(COUNTS) if status == 'done' else None
    if processed_at is _MISSING:
        processed_at = '2026-12-01T10:00:00+09:00' if status == 'done' else None
    return dict(session=dict(session_id=session_id, status=status,
                            processed_at=processed_at, result=result),
                last_result=dict(COUNTS), pending_count=0)


class MemoryStatusTests(unittest.TestCase):
    def test_initial_saving_and_operation_validation(self):
        initial = initial_status()
        self.assertEqual((initial['schema'], initial['status'], initial['operation_id']), (2, 'idle', 0))
        self.assertEqual(initial['raw']['status'], 'idle')
        self.assertIsNone(initial['session_id'])
        saving = saving_status(4)
        self.assertEqual((saving['status'], saving['operation_id']), ('saving', 4))
        for stage in ('raw', 'tasks', 'memory'):
            self.assertEqual(saving[stage]['status'], 'pending')
        for invalid in (True, False, -1, 1.5, '1', None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                initial_status(invalid)

    def test_correlated_done_with_waiting_or_saved_memory(self):
        for status, count in (('waiting', 1), ('waiting', 5), ('saved', 0)):
            value = normalize_result(receipt(processing(task_receipt()), status=status, pending_count=count), 8)
            self.assertEqual(value['raw'], {'status': 'saved'})
            self.assertEqual(value['tasks']['status'], 'done')
            self.assertEqual(value['tasks']['session_id'], SESSION)
            self.assertEqual(value['tasks']['counts'], {key: COUNTS[key] for key in tuple(COUNTS)[:4]})
            self.assertIsNone(value['tasks']['remaining'])
            self.assertEqual(value['memory'], dict(status=status, pending_count=count))

    def test_raw_ack_requires_valid_uuid_spelling_and_exact_queue_bool(self):
        for bad in (None, '', 'synthetic', '{' + SESSION + '}', 'urn:uuid:' + SESSION,
                    SESSION.replace('-', '_'), SESSION[:-1] + 'g'):
            data = receipt(processing(task_receipt())); data['session_id'] = bad
            self.assertEqual(normalize_result(data, 1)['raw']['status'], 'unknown')
        for bad in (None, {}, {'enqueued': 1}, {'enqueued': 'true'}):
            data = receipt(processing(task_receipt())); data['memory_queue'] = bad
            value = normalize_result(data, 1)
            self.assertEqual(value['raw']['status'], 'unknown')
            self.assertEqual(value['tasks']['status'], 'unknown')
            self.assertIsNone(value['session_id'])

    def test_aggregate_last_result_empty_and_other_session_never_prove_done(self):
        for tasks in (processing(), processing(task_receipt(OTHER)),
                      dict(status='done', remaining=0, counts=COUNTS, last_result=COUNTS), None):
            value = normalize_result(receipt(tasks), 1)
            self.assertEqual(value['tasks']['status'], 'unknown')
            self.assertIsNone(value['tasks']['counts'])
            self.assertEqual(value['memory']['status'], 'waiting')

    def test_duplicate_current_entries_are_ambiguous(self):
        value = normalize_result(receipt(processing(task_receipt(), task_receipt())), 1)
        self.assertEqual(value['tasks']['status'], 'unknown')
        self.assertEqual(value['raw']['status'], 'saved')

    def test_all_six_counts_require_nonnegative_exact_integers(self):
        for key in COUNTS:
            for bad in (None, True, False, -1, 0.5, '0', float('nan'), float('inf')):
                row = task_receipt(); row['result'][key] = bad
                value = normalize_result(receipt(processing(row)), 1)
                with self.subTest(key=key, bad=bad):
                    self.assertEqual(value['tasks']['status'], 'unknown')
                    self.assertEqual(value['raw']['status'], 'saved')
                    self.assertEqual(value['memory']['status'], 'waiting')
            row = task_receipt(); del row['result'][key]
            self.assertEqual(normalize_result(receipt(processing(row)), 1)['tasks']['status'], 'unknown')

    def test_zero_counts_are_valid_and_extra_task_content_is_not_exposed(self):
        row = task_receipt(result={key: 0 for key in COUNTS})
        row['result']['private_task'] = 'private sentinel'
        data = receipt(processing(row)); data['private'] = 'private sentinel'
        value = normalize_result(data, 1)
        self.assertEqual(value['tasks']['status'], 'done')
        self.assertEqual(value['tasks']['counts'], dict(created=0, updated=0, cancelled=0, completed=0))
        self.assertNotIn('private sentinel', json.dumps(value))

    def test_invalid_task_stage_preserves_raw_and_memory(self):
        cases = [dict(status='future', processed=[]), dict(status='done', processed=None),
                 dict(status='done', processed=[None]),
                 processing(task_receipt(processed=1)), processing(task_receipt(status='pending'))]
        for tasks in cases:
            value = normalize_result(receipt(tasks, status='saved', pending_count=0), 1)
            self.assertEqual(value['raw']['status'], 'saved')
            self.assertEqual(value['tasks']['status'], 'unknown')
            self.assertEqual(value['memory']['status'], 'saved')

    def test_busy_remaining_do_not_expose_aggregate_count_or_hide_matching_done(self):
        for status in ('busy', 'remaining'):
            tasks = processing(status=status); tasks['remaining'] = 19
            value = normalize_result(receipt(tasks), 1)
            self.assertEqual(value['tasks']['status'], status)
            self.assertIsNone(value['tasks']['remaining'])
            tasks['processed'] = [task_receipt()]
            tasks['counts'] = dict(COUNTS)
            self.assertEqual(normalize_result(receipt(tasks), 1)['tasks']['status'], 'done')

    def test_p5_malformed_stage_preserves_verified_task_done(self):
        for status, count in (('error', 0), ('saved', True), ('waiting', -1), ('waiting', '1')):
            value = normalize_result(receipt(processing(task_receipt()), status=status, pending_count=count), 1)
            self.assertEqual(value['raw']['status'], 'saved')
            self.assertEqual(value['tasks']['status'], 'done')
            self.assertEqual(value['memory'], dict(status='unknown', pending_count=None))
        value = normalize_result(receipt(processing(task_receipt()), pending_count=None), 1)
        self.assertEqual(value['memory'], dict(status='waiting', pending_count=None))

    def test_raw_only_does_not_infer_task_registration_or_p5_completion(self):
        value = normalize_result(receipt(enqueued=False), 1)
        self.assertEqual(value['raw']['status'], 'saved')
        self.assertEqual(value['tasks']['status'], 'unknown')
        self.assertEqual(value['memory']['status'], 'not_queued')

    def test_no_unconfirmed_top_level_task_alias(self):
        data = receipt(); data['task_processing'] = processing(task_receipt())
        self.assertEqual(normalize_result(data, 1)['tasks']['status'], 'unknown')

    def test_processing_error_preserves_ack_task_but_never_infers_p5_success(self):
        for status_code in (409, 502, 200, None):
            value = normalize_processing_error(True, SESSION, processing(task_receipt()),
                {'status': 'saved', 'pending_count': 0, 'detail': 'private sentinel'}, status_code, 3)
            self.assertEqual(value['operation_id'], 3)
            self.assertEqual(value['raw']['status'], 'saved')
            self.assertEqual(value['tasks']['status'], 'done')
            self.assertEqual(value['memory']['status'], 'unknown')
            self.assertNotIn('private sentinel', json.dumps(value))

    def test_processing_error_without_verified_raw_never_claims_task_done(self):
        for saved, session_id in ((False, SESSION), (1, SESSION),
                                  (True, SESSION[:-1] + 'g'), (True, 'bad')):
            value = normalize_processing_error(saved, session_id, processing(task_receipt()), {}, 502, 1)
            self.assertEqual(value['raw']['status'], 'unknown')
            self.assertEqual(value['tasks']['status'], 'unknown')

    def test_get_recovers_exact_current_session_only_and_preserves_memory(self):
        current = normalize_result(receipt(), 5)
        before = deepcopy(current)
        body = session_status(); body['pending_count'] = 999
        recovered = recover_task_status(current, body)
        self.assertEqual(recovered['tasks']['status'], 'done')
        self.assertEqual(recovered['memory'], current['memory'])
        self.assertEqual(recovered['operation_id'], 5)
        self.assertEqual(current, before)
        for body in (session_status(session_id=OTHER), {'last_result': COUNTS}, {}, None):
            self.assertEqual(recover_task_status(current, body), current)

    def test_get_pending_not_registered_and_invalid_result(self):
        current = normalize_result(receipt(), 1)
        for status in ('pending', 'not_registered'):
            value = recover_task_status(current, session_status(status))
            self.assertEqual(value['tasks']['status'], status)
            self.assertIsNone(value['tasks']['counts'])
        for body in (session_status(result={}), session_status('future'), {'session': []}):
            self.assertEqual(recover_task_status(current, body), current)

    def test_get_never_downgrades_done_or_fabricates_raw_ack(self):
        done = normalize_result(receipt(processing(task_receipt())), 2)
        for body in (session_status('pending'), session_status('not_registered'), None, session_status(session_id=OTHER)):
            self.assertEqual(recover_task_status(done, body), done)
        unknown = normalize_result({}, 2)
        self.assertEqual(recover_task_status(unknown, session_status()), unknown)
        self.assertEqual(recover_task_status(saving_status(3), session_status()), saving_status(3))

    def test_normalization_does_not_mutate_input_and_recovery_projects_fields(self):
        data = receipt(processing(task_receipt())); before = deepcopy(data)
        current = normalize_result(data, 1)
        self.assertEqual(data, before)
        current['private'] = 'private sentinel'; current['tasks']['private'] = 'private sentinel'
        value = recover_task_status(current, {'private': 'private sentinel'})
        self.assertNotIn('private sentinel', json.dumps(value))
        self.assertNotIn('private', value)
        self.assertEqual(value['tasks']['status'], 'done')

    def test_shared_processing_validator_checks_totals_remaining_and_all_duplicates(self):
        wrong_total = processing(task_receipt()); wrong_total['counts']['created'] += 1
        wrong_remaining = processing(task_receipt()); wrong_remaining['remaining'] = 1
        bool_remaining = processing(task_receipt()); bool_remaining['remaining'] = False
        other_duplicate = processing(task_receipt(), task_receipt(OTHER), task_receipt(OTHER))
        for tasks in (wrong_total, wrong_remaining, bool_remaining, other_duplicate):
            self.assertEqual(normalize_result(receipt(tasks), 1)['tasks']['status'], 'unknown')

    def test_shared_processing_error_instance_is_supported_without_exposing_details(self):
        from src.memory_server_client import MemoryProcessingError, MemoryServerHTTPError
        failure = MemoryProcessingError(SESSION, MemoryServerHTTPError(502, {
            'code': 'memory_processing_failed', 'task_processing': processing(task_receipt()),
            'private': 'private sentinel'}))
        value = normalize_processing_error(failure.raw_saved, failure.session_id,
            failure.task_processing, failure.processing_detail, failure.status_code, 7)
        self.assertEqual(value['raw']['status'], 'saved')
        self.assertEqual(value['tasks']['status'], 'done')
        self.assertEqual(value['memory']['status'], 'unknown')
        self.assertNotIn('private sentinel', json.dumps(value))

    def test_unknown_current_schema_cannot_be_recovered_as_current_session_success(self):
        for current in (None, {}, {'schema': 1}, {'schema': True}, {'schema': 2.0},
                        dict(initial_status(), operation_id=True)):
            value = recover_task_status(current, session_status())
            self.assertEqual(value['status'], 'result')
            self.assertEqual(value['raw']['status'], 'unknown')
            self.assertEqual(value['tasks']['status'], 'unknown')

    def test_get_done_requires_timezone_aware_processed_time(self):
        current = normalize_result(receipt(), 1)
        for stamp in (None, '', True, 1, {}, 'bad', '2026-12-01', '2026-12-01T10:00:00'):
            with self.subTest(stamp=stamp):
                value = recover_task_status(current, session_status(processed_at=stamp))
                self.assertEqual(value['tasks']['status'], 'unknown')
        for stamp in ('2026-12-01T01:00:00Z', '2026-12-01T10:00:00+09:00', '2026-12-01T01:00:00+00:00'):
            value = recover_task_status(current, session_status(processed_at=stamp))
            self.assertEqual(value['tasks']['status'], 'done')

    def test_get_nonterminal_with_result_or_timestamp_is_unknown(self):
        current = normalize_result(receipt(processing(status='busy')), 1)
        for status in ('pending', 'not_registered'):
            for body in (session_status(status, result=dict(COUNTS)),
                         session_status(status, processed_at='2026-12-01T01:00:00Z')):
                value = recover_task_status(current, body)
                self.assertEqual(value['tasks']['status'], 'unknown')
                self.assertEqual(value['raw']['status'], 'saved')
                self.assertEqual(value['memory'], current['memory'])

    def test_get_contradiction_does_not_erase_previously_confirmed_done(self):
        done = normalize_result(receipt(processing(task_receipt())), 1)
        for body in (session_status('pending', result=dict(COUNTS)),
                     session_status('not_registered', processed_at='2026-12-01T01:00:00Z'),
                     session_status(processed_at=None)):
            self.assertEqual(recover_task_status(done, body), done)

    def test_legacy_raw_and_get_preserve_32_hex_session_and_reject_36_same_bits(self):
        legacy = SESSION.replace('-', '')
        data = receipt(); data['session_id'] = legacy
        current = normalize_result(data, 1)
        self.assertEqual(current['raw']['status'], 'saved')
        self.assertEqual(current['session_id'], legacy)
        recovered = recover_task_status(current, session_status(session_id=legacy))
        self.assertEqual(recovered['tasks']['status'], 'done')
        self.assertEqual(recovered['session_id'], legacy)
        self.assertEqual(recovered['tasks']['session_id'], legacy)
        mismatch = recover_task_status(current, session_status(session_id=SESSION))
        self.assertEqual(mismatch['tasks']['status'], 'unknown')
        self.assertEqual(mismatch['session_id'], legacy)

    def test_processed_rows_match_exact_legacy_spelling_not_uuid_bits(self):
        legacy = SESSION.replace('-', '')
        for row_id, expected in ((legacy, 'done'), (SESSION, 'unknown')):
            data = receipt(processing(task_receipt(row_id))); data['session_id'] = legacy
            value = normalize_result(data, 1)
            self.assertEqual(value['tasks']['status'], expected)
            self.assertEqual(value['session_id'], legacy)
        # Same bits with different DB spellings are distinct rows, not duplicate IDs.
        data = receipt(processing(task_receipt(legacy), task_receipt(SESSION)))
        data['session_id'] = legacy
        self.assertEqual(normalize_result(data, 1)['tasks']['status'], 'done')

    def test_case_is_preserved_and_used_for_processed_and_get_correlation(self):
        original = 'AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA'
        data = receipt(processing(task_receipt(original))); data['session_id'] = original
        done = normalize_result(data, 1)
        self.assertEqual(done['tasks']['status'], 'done')
        self.assertEqual(done['session_id'], original)
        data['extract_result']['task_processing'] = processing(task_receipt(original.lower()))
        unknown = normalize_result(data, 1)
        self.assertEqual(unknown['tasks']['status'], 'unknown')
        self.assertEqual(recover_task_status(unknown, session_status(session_id=original.lower()))['tasks']['status'], 'unknown')
        self.assertEqual(recover_task_status(unknown, session_status(session_id=original))['tasks']['status'], 'done')

    def test_partial_error_preserves_original_legacy_and_uppercase_id(self):
        for original in (SESSION.replace('-', ''), 'AAAAAAAAAAAA4AAA8AAAAAAAAAAAAAAA'):
            value = normalize_processing_error(True, original, processing(task_receipt(original)), {}, 502, 1)
            self.assertEqual(value['raw']['status'], 'saved')
            self.assertEqual(value['tasks']['status'], 'done')
            self.assertEqual(value['session_id'], original)
            self.assertEqual(value['tasks']['session_id'], original)


if __name__ == '__main__':
    unittest.main()
