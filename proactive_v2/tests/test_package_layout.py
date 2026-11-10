"""proactive_v2 분리 후 실행 경로·호환 wrapper·설정 보존 확인. 장치와 모델을 열지 않는다."""
import importlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
WRAPPERS = ('visual_intent', 'visual_intent_bridge', 'visual_intent_live', 'visual_intent_process',
            'visual_intent_metrics', 'device_runtime', 'visual_intent_server')


@pytest.mark.parametrize('name', WRAPPERS)
def test_old_import_path_is_same_module(name):
    old = importlib.import_module(f'proactive_v1.{name}')
    assert old is importlib.import_module(f'proactive_v2.{name}')


def test_v1_feature_modules_do_not_import_v2():
    for path in (ROOT / 'proactive_v1').glob('*.py'):
        if path.stem not in WRAPPERS:
            assert 'proactive_v2' not in path.read_text(encoding='utf-8'), path.name


@pytest.mark.parametrize('module', ['proactive_v2.device_runtime', 'proactive_v2.visual_intent_server',
                                    'proactive_v1.device_runtime', 'proactive_v1.visual_intent_server'])
def test_entry_points_parse_help_without_devices(module):
    result = subprocess.run([sys.executable, '-B', '-m', module, '--help'], cwd=ROOT,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert '--help' in result.stdout


def test_v2_settings_keep_operating_values():
    intent = json.loads((ROOT / 'proactive_v2/visual_intent_settings.json').read_text(encoding='utf-8'))
    assert intent['observation_max_age_seconds'] == 20.0
    assert intent['inference_requires_task'] is True
    assert intent['block_on_sound_rms'] is False
    assert intent['speech_end_hold_seconds'] == 3.0
    operations = json.loads((ROOT / 'proactive_v2/operations_settings.json').read_text(encoding='utf-8'))
    assert operations['presence']['hold_seconds'] == 600
    retention = operations['retention']
    assert (retention['decision_days'], retention['observation_days']) == (7, 7)
    assert (retention['error_days'], retention['stats_days'], retention['task_history_days']) == (30, 30, 30)


def test_device_defaults_point_to_v2_and_shared_v1_settings(monkeypatch):
    from proactive_v2 import device_runtime
    captured = {}

    class Stop(Exception):
        pass

    def parse_args(parser):
        captured.update({a.dest: a.default for a in parser._actions if a.dest != 'help'})
        raise Stop
    monkeypatch.setattr(device_runtime.argparse.ArgumentParser, 'parse_args', parse_args)
    with pytest.raises(Stop):
        device_runtime.main()
    assert captured['devices'] == ROOT / 'proactive_v1/laptop_settings.json'
    assert captured['intent_settings'] == ROOT / 'proactive_v2/visual_intent_settings.json'
    assert captured['operations'] == ROOT / 'proactive_v2/operations_settings.json'
    assert all(path.is_file() for path in captured.values())
