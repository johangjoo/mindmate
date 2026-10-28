"""V1 실행 선택과 JHJ HTTP 계약. 외부 작업은 하지 않는다."""
import json
from unittest.mock import patch

import pytest
import main
from db import remote_memory_helper as helper


def test_v1_selects_direct_rule_service():
    with patch('sys.argv', ['main.py', '--proactive-v1']):
        args = main._parse_args()
    with patch('proactive_v1.rule_service.RuleBasedService') as factory:
        service = main._start_proactive(args)
        assert service is factory.return_value
        assert factory.call_args.args[0].enabled


@pytest.mark.parametrize('flags', [
    ['--proactive-v1', '--proactive-v2'], ['--proactive-v1', '--no-proactive'],
    ['--proactive-v1', '--proactive'], ['--proactive-v1', '--visual-intent-permission'],
])
def test_v1_rejects_conflicting_modes(flags):
    with patch('sys.argv', ['main.py', *flags]), pytest.raises(SystemExit):
        main._parse_args()


def test_v2_alias_keeps_visual_intent():
    with patch('sys.argv', ['main.py', '--proactive-v2']):
        assert main._parse_args().visual_intent


def test_future_task_http_contract_preserves_dates_and_uses_authenticated_user():
    from io import BytesIO
    calls = []
    def respond(request, timeout):
        calls.append(request)
        data = {'user_id': 'test-user'} if request.full_url.endswith('/users/test-user') else [
            {'task_id': 8, 'due_date': '2026-10-28', 'due_time': '15:00:00',
             'scheduled_at': '2026-10-28T06:00:00+00:00'}]
        return BytesIO(json.dumps(data).encode())
    with patch.object(helper, 'MEMORY_API_KEY', 'test-key'), patch.object(helper, 'urlopen', side_effect=respond):
        rows = helper.list_future_tasks('test-user', task_date='2026-10-28', ready_only=False, limit=500)
    assert rows[0]['scheduled_at'] == '2026-10-28T06:00:00+00:00'
    assert calls[-1].full_url.endswith('/users/test-user/future-tasks?task_date=2026-10-28&ready_only=false&limit=500')
    assert calls[-1].get_header('X-api-key') == 'test-key'
