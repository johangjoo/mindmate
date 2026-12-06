"""배포 폴더에서 실행하는 무장치 인계 점검. 표준 라이브러리만 사용한다."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest


BUNDLE = Path(__file__).resolve().parents[1]


class InstallationTests(unittest.TestCase):
    def command(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as elsewhere:
            return subprocess.run(
                [sys.executable, '-I', '-B', str(BUNDLE / 'run.py'), *args],
                cwd=elsewhere, env=env, encoding='utf-8', errors='replace', capture_output=True,
                timeout=60,
            )

    def test_role_help_from_outside_bundle(self):
        for role in ('web', 'gui', 'server', 'device', 'check'):
            with self.subTest(role=role):
                result = self.command(role, '--help')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('--help', result.stdout)

    def test_missing_device_configuration_does_not_report_ready_or_print_secrets(self):
        secret = 'private-test-value-must-never-be-printed'
        env = dict(os.environ, PYTHONUTF8='1', OPENAI_API_KEY=secret, MINDMATE_SERVER_URL='',
                   MINDMATE_VLM_SERVER_URL='', MEMORY_API_BASE_URL='', MINDMATE_VLM_SERVER_TOKEN='')
        result = self.command('check', 'device', env=env)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('MINDMATE_VLM_SERVER_URL', result.stdout)
        self.assertNotIn(secret, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
