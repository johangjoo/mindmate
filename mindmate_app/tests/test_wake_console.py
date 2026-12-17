"""Only synthetic JSONL, with an in-memory stand-in for CONOUT$."""
import io
import json
import unittest
from unittest.mock import patch

from mindmate_app import wake_console


def render(*events):
    lines = [json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n" for event in events]
    sink = io.StringIO()
    with patch.object(wake_console.time, "strftime", return_value="16:02:03"):
        wake_console.display(lines, sink)
    return sink.getvalue()


class WakeConsoleTests(unittest.TestCase):
    def test_partial_changes_and_short_first_syllable(self):
        output = render({"wake": "별빛아"}, [-30, "빛", None, False, 0],
                        [-28, "빛", None, False, 0], [-27, "빛아", None, False, 0],
                        [-70, "", None, True, 0], [-30, "별비차", "별비차", False, 0],
                        [-30, "별비차", "별비차", False, 0])
        self.assertIn("16:02:03 호출어  별빛아", output)
        self.assertEqual(output.count("중간  "), 2)
        self.assertIn("끝까지 불일치  빛아", output)
        self.assertEqual(output.count("일치  별비차 → 후보 별비차"), 2)

    def test_silence_only_refreshes_the_meter_and_drops_accumulate(self):
        output = render({"wake": "별빛아"}, *([[-80, "", None, True, 0]] * 60),
                        [-39, "", None, False, 2], [-20, "", None, False, 1])
        self.assertEqual(output.count("\n"), 6)
        self.assertIn("입력 누락 +2 (누계 2)", output)
        self.assertIn("입력 누락 +1 (누계 3)", output)
        self.assertTrue(output.endswith("입력  -20 dBFS  누락 3"))

    def test_empty_asr_after_a_short_burst_and_steady_noise(self):
        output = render([-22, "", None, False, 0], [-80, "", None, True, 0],
                        [-38, "", None, False, 0], [-40, "", None, True, 0],
                        [-63, "", None, False, 0], [-94, "", None, True, 0])
        self.assertEqual(output.count("인식 글자 없음"), 1)
        self.assertIn("최대 -22 dBFS", output)

    def test_name_change_resets_partial_and_sanitizes_text(self):
        output = render({"wake": "별빛아"}, [-30, "별", None, False, 0],
                        {"wake": "포\n포야"}, [-75, "", None, True, 0],
                        [-22, "\x1b포\t포야", "포포야\u202e", True, 0])
        self.assertIn("호출어  포포야", output)
        self.assertNotIn("불일치", output)
        self.assertIn("일치  포포야 → 후보 포포야", output)
        for control in ("\x1b", "\t", "\u202e"):
            self.assertNotIn(control, output)

    def test_malformed_input_never_echoes_raw_lines(self):
        sink = io.StringIO()
        wake_console.display([b"bad\n", b"\xff\n", b'[1, "bad", null, false, -1]\n',
                              b'{"wake":"ok"}\n'], sink)
        self.assertNotIn("bad", sink.getvalue())
        self.assertIn("호출어  ok", sink.getvalue())
