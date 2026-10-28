"""본 앱 옵션과 수명 연결. 외부 API와 장치를 열지 않는다."""
from types import SimpleNamespace
from unittest.mock import Mock, patch
import main


def test_default_launch_does_not_start_devices_or_model():
    with patch('sys.argv', ['main.py']):
        args = main._parse_args()
    with patch('proactive_v1.service.ProactiveService') as factory:
        assert main._start_proactive(args) is None
        factory.assert_not_called()


def test_flag_starts_service_and_keeps_main_session_state():
    with patch('sys.argv', ['main.py', '--proactive']):
        args = main._parse_args()
    with patch('proactive_v1.service.ProactiveService') as factory:
        instance = main._start_proactive(args)
        assert factory.call_args.args[0].enabled
        assert factory.call_args.args[1] is main.session_state
        instance.start.assert_called_once()


def test_service_initialization_failure_preserves_normal_app():
    with patch('sys.argv', ['main.py', '--proactive']):
        args = main._parse_args()
    with patch('proactive_v1.service.ProactiveService', side_effect=RuntimeError('test')):
        assert main._start_proactive(args) is None


def test_main_routes_permission_and_closes_service():
    service = Mock()
    service.handle_text.return_value = True
    main.session_state.session_ready_event.set()
    with patch.object(main, '_check_api_key'), patch.object(main, '_setup_signal_handler'), \
         patch.object(main, '_parse_args', return_value=SimpleNamespace(agent='study')), \
         patch.object(main, '_start_proactive', return_value=service), \
         patch.object(main, 'RealtimeClient') as client, patch('builtins.input', side_effect=['응', 'q']), \
         patch.object(main, '_submit_user_input') as submit:
        main.main()
        submit.assert_not_called()
        service.handle_text.assert_called_once_with('응')
        service.close.assert_called_once()
        client.return_value.close.assert_called_once()
