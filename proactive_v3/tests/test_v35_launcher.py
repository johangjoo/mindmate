import os
from pathlib import Path
import runpy
import subprocess
import sys
from unittest.mock import Mock

import pytest


LAUNCHER = Path(__file__).resolve().parents[2] / 'v3.5' / 'run.py'


def launch(cwd, *args):
    return subprocess.run([sys.executable, str(LAUNCHER), *args], cwd=cwd, capture_output=True,
                          encoding='utf-8', env=dict(os.environ, PYTHONIOENCODING='utf-8'), timeout=10)


def test_top_level_help_from_version_directory():
    result = launch(LAUNCHER.parent, '--help')
    assert result.returncode == 0, result.stderr
    assert all(mode in result.stdout for mode in ('web', 'gui', 'device', 'server'))


@pytest.mark.parametrize('mode,option', [('web', '--no-browser'), ('gui', '--help'),
                                         ('device', '--proactive-level'), ('server', '--host')])
def test_subcommand_help_lists_only_v35_and_rejects_downgrade(tmp_path, mode, option):
    result = launch(tmp_path, mode, '--help')
    assert result.returncode == 0, result.stderr
    assert '--policy {score_v3_5}' in result.stdout and option in result.stdout
    rejected = launch(tmp_path, mode, '--policy=score_v3')
    assert rejected.returncode == 2 and 'score_v3_5' in rejected.stderr


def test_web_forwards_options_from_another_working_directory(tmp_path, monkeypatch):
    from proactive_v3 import web

    start = Mock()
    monkeypatch.setattr(web, 'create_web_server', start)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, 'argv', [str(LAUNCHER), 'web', '--no-browser', '--port', '8788',
                                      '--python', 'relative-python'])
    runpy.run_path(str(LAUNCHER), run_name='__main__')
    port, factory, policy = start.call_args.args
    assert port == 8788 and factory().decision_policy == policy == 'score_v3_5'
    assert Path(factory().settings.python_executable) == tmp_path / 'relative-python'
    assert Path.cwd() == tmp_path


@pytest.mark.parametrize('python_args', [[], ['--python', 'GPU Python/python.exe']])
def test_server_uses_caller_worker_path_or_current_interpreter(tmp_path, monkeypatch, python_args):
    from proactive_v2 import visual_intent_server

    start = Mock()
    monkeypatch.setattr(visual_intent_server, 'create_server', start)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, 'argv', [str(LAUNCHER), 'server', *python_args])
    runpy.run_path(str(LAUNCHER), run_name='__main__')
    factory = start.call_args.args[2]
    expected = str(tmp_path / python_args[1]) if python_args else sys.executable
    assert factory().settings.python_executable == expected
