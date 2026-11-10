import subprocess
import sys
from types import SimpleNamespace


def test_device_import_does_not_need_experiment_package_or_torch():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run([sys.executable, '-B', '-S', '-c',
        'import sys; import proactive_v1.device_runtime; '
        'assert "torch" not in sys.modules; '
        'assert not any(m.startswith("experiments") for m in sys.modules)'],
        cwd=root, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_standalone_session_follows_voice_connection():
    from proactive_v1.device_runtime import DeviceSession
    session = DeviceSession()
    assert not session.is_connected
    connection = [True]
    session.service = SimpleNamespace(voice=SimpleNamespace(_connection_ready=lambda: connection[0]))
    assert session.is_connected and session.is_session_configured
    connection[0] = False
    assert not session.is_connected
