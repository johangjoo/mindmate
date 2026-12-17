"""Hardware-free checks for bounded, read-only Pi diagnostics."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np


SPEC = importlib.util.spec_from_file_location("robot_check_t210", Path(__file__).resolve().parents[1] / "raspberry_pi/robot_check.py")
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)


class RobotCheckTests(unittest.TestCase):
    def test_time_limits_reject_unbounded_values(self):
        for arguments in (("--seconds", "nan"), ("--seconds", "31"), ("--pir-seconds", "121"), ("--seconds", "0")):
            with self.subTest(arguments=arguments), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    check.parser().parse_args(arguments)

    def test_pir_only_reads_gpio27_and_rejects_active_output(self):
        for raw, expected in (("27: ip pd | hi // GPIO27 = input", 1), ("27: ip pn | lo // GPIO27 = input\n", 0)):
            with patch.object(check.subprocess, "run", return_value=SimpleNamespace(stdout=raw)) as run:
                self.assertEqual(check.read_pir(), expected)
                self.assertEqual(run.call_args.args[0], ["pinctrl", "get", "27"])
                self.assertEqual(run.call_args.kwargs["timeout"], 1)
        for raw in ("27: no pd | -- // GPIO27 = none", "27: op dh | hi", "27: a0 pu | hi", "26: ip pd | hi", "", "27: ip pd | hi\n27: op dh | lo"):
            with self.subTest(raw=raw), patch.object(check.subprocess, "run", return_value=SimpleNamespace(stdout=raw)) as run:
                with self.assertRaises(ValueError):
                    check.read_pir()
                self.assertEqual(run.call_count, 1)

    def test_pir_counts_both_edges_without_false_success_for_steady_high(self):
        self.assertEqual(check.summarize_levels([0, 0, 1, 1, 0])["rising_edges"], 1)
        self.assertEqual(check.summarize_levels([0, 0, 1, 1, 0])["falling_edges"], 1)
        args = check.parser().parse_args(["pir", "--pir-seconds", "1"])
        with patch.object(check, "read_pir", return_value=1), patch.object(check.time, "monotonic", side_effect=[0, 0, .2, 2]), patch.object(check.time, "sleep"):
            data = check.check_pir(args)
        self.assertEqual(data["status"], "review")
        self.assertEqual(data["measurements"]["high_samples"], 2)

    def test_timeout_is_reported_and_uses_current_python(self):
        args = check.parser().parse_args(["mic", "--seconds", "2", "--input-device", "3"])
        with patch.object(check.subprocess, "run", side_effect=subprocess.TimeoutExpired("worker", 17)) as run:
            data = check.run_isolated("mic", args)
        self.assertEqual(data["status"], "error")
        self.assertEqual(run.call_args.args[0][0], sys.executable)
        self.assertIn("--input-device", run.call_args.args[0])
        self.assertEqual(run.call_args.kwargs["timeout"], 17)

    def test_native_noise_does_not_break_worker_json(self):
        payload = check.result("camera", "observed", "프레임", frames=20)
        completed = SimpleNamespace(returncode=0, stdout="native notice\n" + json.dumps(payload) + "\n", stderr="")
        with patch.object(check.subprocess, "run", return_value=completed):
            self.assertEqual(check.run_isolated("camera", check.parser().parse_args([])), payload)

    def test_crash_or_wrong_worker_result_is_error(self):
        for completed in (SimpleNamespace(returncode=-11, stdout="", stderr="camera busy"),
                          SimpleNamespace(returncode=0, stdout=json.dumps(check.result("speaker", "review", "x")), stderr="")):
            with patch.object(check.subprocess, "run", return_value=completed):
                self.assertEqual(check.run_isolated("camera", check.parser().parse_args([]))["status"], "error")

    def test_json_all_continues_after_one_hardware_error(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        def fake(name, args):
            return check.result(name, "error" if name == "camera" else "review", "확인")
        with patch.object(check, "run_isolated", side_effect=fake) as run, contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = check.main(["all", "--json"])
        payload = json.loads(stdout.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual(run.call_count, 4)
        self.assertFalse(payload["media_saved"])
        self.assertFalse(payload["media_transmitted"])
        self.assertEqual([item["check"] for item in payload["checks"]], list(check.CHECKS))

    def test_profile_and_overrides_do_not_mutate_settings(self):
        args = check.parser().parse_args(["mic", "--input-device", "7", "--sample-rate", "48000"])
        with patch.object(Path, "exists", return_value=True), patch.object(Path, "read_text", return_value='{"sample_rate":24000,"input_device":2,"output_device":5}'):
            self.assertEqual(check.audio_options(args), (48000, 7, 5))

    def test_unexpected_microphone_is_not_silently_selected(self):
        fake_sd = SimpleNamespace(query_devices=lambda *a: {"name": "Unrelated USB Mic"})
        with patch.dict(sys.modules, {"sounddevice": fake_sd}), patch.object(check, "audio_options", return_value=(24000, 2, 3)):
            data = check.check_mic(check.parser().parse_args(["mic"]))
        self.assertEqual(data["status"], "error")

    def test_microphone_metrics_and_stream_cleanup(self):
        class Stream:
            closed = False
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                self.closed = True
            def read(self, frames):
                return np.full((frames, 1), .25, dtype=np.float32), False
        stream = Stream()
        fake_sd = SimpleNamespace(query_devices=lambda *a: {"name": "seeed2micvoicec"},
                                  check_input_settings=lambda **kw: None, InputStream=lambda **kw: stream)
        args = check.parser().parse_args(["mic", "--seconds", ".5"])
        with patch.dict(sys.modules, {"sounddevice": fake_sd}), patch.object(check, "audio_options", return_value=(24000, 2, 3)):
            data = check.check_mic(args)
        self.assertEqual(data["measurements"]["samples"], 12000)
        self.assertAlmostEqual(data["measurements"]["rms"], .25)
        self.assertEqual(data["measurements"]["clipped_samples"], 0)
        self.assertTrue(stream.closed)

    def test_speaker_is_short_low_amplitude_and_not_claimed_heard(self):
        class Stream:
            closed = False
            audio = None
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                self.closed = True
            def write(self, data):
                self.audio = data
                return False
        stream = Stream()
        fake_sd = SimpleNamespace(query_devices=lambda *a: {"name": "USB Audio", "max_output_channels": 2},
                                  check_output_settings=lambda **kw: None, OutputStream=lambda **kw: stream)
        with patch.dict(sys.modules, {"sounddevice": fake_sd}), patch.object(check, "audio_options", return_value=(24000, 2, 3)):
            data = check.check_speaker(check.parser().parse_args(["speaker"]))
        self.assertLessEqual(float(np.max(np.abs(stream.audio))), .020001)
        self.assertEqual(stream.audio.shape, (16800, 2))
        self.assertTrue(stream.closed)
        self.assertIsNone(data["measurements"]["heard"])
        self.assertEqual(data["status"], "review")

    def test_camera_releases_device_when_capture_fails(self):
        class Camera:
            closed = False
            @staticmethod
            def global_camera_info():
                return [{"Model": "imx219"}]
            def create_video_configuration(self, **kw):
                return kw
            def configure(self, config):
                pass
            def start(self):
                pass
            def capture_array(self):
                raise RuntimeError("capture failed")
            def close(self):
                self.closed = True
        cam = Camera()
        factory = unittest.mock.Mock(return_value=cam)
        factory.global_camera_info = Camera.global_camera_info
        with patch.dict(sys.modules, {"picamera2": SimpleNamespace(Picamera2=factory)}):
            with self.assertRaisesRegex(RuntimeError, "capture failed"):
                check.check_camera(check.parser().parse_args(["camera"]))
        self.assertTrue(cam.closed)

    def test_worker_hardware_error_remains_json(self):
        stdout = io.StringIO()
        with patch.object(check, "check_camera", side_effect=RuntimeError("Camera in use")), contextlib.redirect_stdout(stdout):
            code = check.worker(check.parser().parse_args(["camera", "--_worker"]))
        self.assertEqual(code, 1)
        data = json.loads(stdout.getvalue())
        self.assertEqual(data["status"], "error")
        self.assertIn("Camera in use", data["measurements"]["error"])

    def test_linux_camera_uses_system_python_without_changing_audio(self):
        with patch.object(check.sys, "platform", "linux"), patch.dict(check.os.environ, {}, clear=True), \
                patch.object(check, "camera_python_from_file", return_value=None), \
                patch.object(Path, "is_file", return_value=True), patch.object(check.os, "access", return_value=True):
            self.assertEqual(check.worker_python("camera"), "/usr/bin/python3")
            self.assertEqual(check.worker_python("mic"), sys.executable)
            self.assertEqual(check.worker_python("speaker"), sys.executable)
            self.assertEqual(check.worker_python("pir"), sys.executable)

    def test_camera_env_overrides_file_without_shell(self):
        with patch.object(check.sys, "platform", "linux"), \
                patch.dict(check.os.environ, {check.CAMERA_PYTHON_KEY: "/opt/pi-camera/bin/python3.13"}), \
                patch.object(check, "camera_python_from_file") as read_file, \
                patch.object(Path, "is_file", return_value=True), patch.object(check.os, "access", return_value=True), \
                patch.object(check.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=json.dumps(check.result("camera", "observed", "x")), stderr="")) as run:
            data = check.run_isolated("camera", check.parser().parse_args(["camera"]))
        read_file.assert_not_called()
        self.assertEqual(data["status"], "observed")
        self.assertEqual(run.call_args.args[0][0], "/opt/pi-camera/bin/python3.13")
        self.assertFalse(run.call_args.kwargs.get("shell", False))

    def test_camera_commands_and_relative_paths_never_run(self):
        for bad in ("python3", "/bin/sh", "/usr/bin/python3 -c evil", "$(python3)", "/usr/bin/python3\nother"):
            with self.subTest(bad=bad), patch.object(check.sys, "platform", "linux"), \
                    patch.dict(check.os.environ, {check.CAMERA_PYTHON_KEY: bad}), patch.object(check.subprocess, "run") as run:
                data = check.run_isolated("camera", check.parser().parse_args(["camera"]))
            self.assertEqual(data["status"], "error")
            run.assert_not_called()

    def test_camera_dotenv_reads_only_literal_key(self):
        contents = 'OTHER=$(do-not-run)\nexport MINDMATE_GESTURE_CAMERA_PYTHON="/usr/bin/python3" # camera\n'
        before = dict(check.os.environ)
        with patch.object(Path, "is_file", return_value=True), patch.object(Path, "read_text", return_value=contents):
            self.assertEqual(check.camera_python_from_file(), "/usr/bin/python3")
        self.assertEqual(dict(check.os.environ), before)

    def test_missing_camera_interpreter_does_not_fallback_silently(self):
        with patch.object(check.sys, "platform", "linux"), \
                patch.dict(check.os.environ, {check.CAMERA_PYTHON_KEY: "/missing/bin/python3"}), \
                patch.object(Path, "is_file", return_value=False), patch.object(check.subprocess, "run") as run:
            self.assertEqual(check.run_isolated("camera", check.parser().parse_args([]))["status"], "error")
        run.assert_not_called()

    def test_default_input_still_captures_without_wpctl(self):
        class Stream:
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                pass
            def read(self, frames):
                return np.full((frames, 1), .1, dtype=np.float32), False
        used_devices = []
        def open_stream(**kwargs):
            used_devices.append(kwargs["device"])
            return Stream()
        fake_sd = SimpleNamespace(query_devices=lambda *a: {"name": "default"},
                                  check_input_settings=lambda **kw: None, InputStream=open_stream)
        with patch.dict(sys.modules, {"sounddevice": fake_sd}), \
                patch.object(check, "audio_options", return_value=(24000, "default", "default")), \
                patch.object(check.subprocess, "run", side_effect=FileNotFoundError("wpctl")) as run:
            data = check.check_mic(check.parser().parse_args(["mic", "--seconds", ".5"]))
        self.assertEqual(data["status"], "observed")
        self.assertEqual(data["measurements"]["samples"], 12000)
        self.assertEqual(used_devices, ["default"])
        self.assertFalse(data["measurements"]["device_is_respeaker"])
        self.assertEqual(data["measurements"]["pipewire_default_source"]["status"], "unverified")
        self.assertEqual(run.call_args.args[0], ["wpctl", "inspect", "@DEFAULT_AUDIO_SOURCE@"])

    def test_pipewire_route_reports_respeaker_name_without_changing_route(self):
        raw = 'id 81, type PipeWire:Interface:Node\n * node.name = "alsa_input.platform-seeed2micvoicec.stereo-fallback"\n * node.description = "ReSpeaker 2-Mics"\n private.key = "not exported"\n'
        with patch.object(check.subprocess, "run", return_value=SimpleNamespace(stdout=raw)) as run:
            data = check.inspect_default_audio_source()
        self.assertTrue(data["respeaker_named"])
        self.assertEqual(data["properties"]["node.description"], "ReSpeaker 2-Mics")
        self.assertNotIn("private.key", data["properties"])
        self.assertEqual(run.call_args.args[0], ["wpctl", "inspect", "@DEFAULT_AUDIO_SOURCE@"])
        self.assertEqual(run.call_args.kwargs["timeout"], 2)
        self.assertFalse(run.call_args.kwargs.get("shell", False))

    def test_wpctl_timeout_and_unknown_source_are_not_relabelled_respeaker(self):
        with patch.object(check.subprocess, "run", side_effect=subprocess.TimeoutExpired("wpctl", 2)):
            self.assertEqual(check.inspect_default_audio_source()["status"], "unverified")
        with patch.object(check.subprocess, "run", return_value=SimpleNamespace(stdout='node.name = "USB microphone"')):
            self.assertFalse(check.inspect_default_audio_source()["respeaker_named"])


if __name__ == "__main__":
    unittest.main()
