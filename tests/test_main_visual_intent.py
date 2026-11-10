from unittest.mock import patch
import pytest
import main


def test_explicit_intent_route_keeps_legacy_factory_unopened():
    with patch('sys.argv',['main.py','--visual-intent']):args=main._parse_args()
    with patch('proactive_v2.visual_intent_live.VisualIntentLiveService') as live, patch('proactive_v1.service.ProactiveService') as old:
        main._start_proactive(args)
        assert live.call_args.args[0].enabled
        live.return_value.start.assert_called_once()
        old.assert_not_called()


@pytest.mark.parametrize('flags',[['--visual-intent','--proactive'],['--visual-intent','--no-proactive'],['--visual-intent-test-task','test']])
def test_conflicting_or_unscoped_flags_fail(flags):
    with patch('sys.argv',['main.py',*flags]),pytest.raises(SystemExit):main._parse_args()
