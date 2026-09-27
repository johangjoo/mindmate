"""하드웨어를 열지 않고 실행 연결과 자원 해제를 검증합니다."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2] / "proactive"
sys.path.insert(0, str(ROOT))

import run
from app.config import load_settings
from app.live import run_live
from app.models import Observation, VisualObservation, AudioObservation


class LaunchTests(unittest.TestCase):
    def test_python_entrypoint_starts_live_without_arguments(self):
        with patch.object(sys, "argv", [str(ROOT / "run.py")]), \
             patch.object(run, "use_project_python"), \
             patch.object(run, "configure_environment"), \
             patch("app.live.run_live", return_value=0) as live:
            self.assertEqual(run.main(), 0)
        self.assertEqual(live.call_args.args[0].root, ROOT)

    def test_current_python_is_used_when_project_venv_is_missing(self):
        with patch.object(Path, "exists", return_value=False), \
             patch("run.subprocess.call") as child:
            run.use_project_python()
        child.assert_not_called()

    def test_project_python_is_used_when_available(self):
        with patch.object(Path, "exists", return_value=True), \
             patch.object(sys, "prefix", str(ROOT / "other-python")), \
             patch.object(sys, "argv", [str(ROOT / "run.py"), "--devices"]), \
             patch("run.subprocess.call", return_value=7) as child:
            with self.assertRaises(SystemExit) as stopped:
                run.use_project_python()
        self.assertEqual(stopped.exception.code, 7)
        self.assertEqual(child.call_args.args[0][1:], [str(ROOT / "run.py"), "--devices"])

    def check_stream_cleanup(self, *, fail=False):
        closed = []
        observation = Observation(datetime.now(), VisualObservation(), AudioObservation())

        def stream():
            try:
                yield observation, object()
            finally:
                closed.append(True)

        source = SimpleNamespace(visual=SimpleNamespace(status=[]), audio=SimpleNamespace(status=[]), stream=stream)
        cv2 = SimpleNamespace(imshow=Mock(), waitKey=Mock(return_value=ord("q")), destroyAllWindows=Mock())
        draw = Mock(side_effect=RuntimeError("render failed")) if fail else Mock(return_value=object())
        settings = load_settings(ROOT)
        with patch.dict(sys.modules, {"cv2": cv2}), \
             patch("app.live.SensorSource", return_value=source), \
             patch("app.live.draw_debug", draw), \
             patch("app.pipeline.ProactivePipeline._log"):
            result = run_live(settings)
        self.assertEqual(result, 3 if fail else 0)
        self.assertEqual(closed, [True])
        cv2.destroyAllWindows.assert_called_once()

    def test_quit_closes_sensor_stream(self):
        self.check_stream_cleanup()

    def test_runtime_error_closes_sensor_stream(self):
        self.check_stream_cleanup(fail=True)


if __name__ == "__main__":
    unittest.main()
