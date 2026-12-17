from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from korean_numbers import normalize_korean_numbers
from spoken_response import prepare_spoken_tts_text


class KoreanNumberTests(unittest.TestCase):
    def test_reported_year_in_actual_tts_text(self):
        self.assertEqual(prepare_spoken_tts_text("올해는 2026년입니다."), "올해는 이천이십육년입니다")
        self.assertEqual(normalize_korean_numbers("2026년도 계획"), "이천이십육년도 계획")

    def test_calendar_and_time_units(self):
        self.assertEqual(normalize_korean_numbers("2026년 6월 10일, 10월 3일"), "이천이십육년 유월 십일, 시월 삼일")
        self.assertEqual(normalize_korean_numbers("오후 3시 30분에 2시간 공부해요"), "오후 세시 삼십분에 두시간 공부해요")

    def test_native_and_sino_counters(self):
        self.assertEqual(normalize_korean_numbers("계란 3개와 20개, 21명, 6개월"), "계란 세개와 스무개, 스물한명, 육개월")

    def test_decimal_at_start_is_not_removed_as_a_list_number(self):
        self.assertEqual(prepare_spoken_tts_text("3.5도입니다."), "삼점오도입니다")
        self.assertEqual(prepare_spoken_tts_text("-3.5도입니다."), "마이너스 삼점오도입니다")

    def test_money_percent_and_units(self):
        self.assertEqual(normalize_korean_numbers("12,500원, 3.5%, 500ml, 2kg"), "만이천오백원, 삼점오퍼센트, 오백밀리리터, 이킬로그램")
        self.assertEqual(normalize_korean_numbers("0.05"), "영점영오")

    def test_existing_hangul_and_identifiers_are_preserved(self):
        text = "이천이십육년, GPT4, v3.12.10"
        self.assertEqual(normalize_korean_numbers(text), text)

    def test_list_cleanup_keeps_number_value_in_sentence(self):
        self.assertEqual(prepare_spoken_tts_text("1. 계란 3개를 준비해요."), "계란 세개를 준비해요")


if __name__ == "__main__":
    unittest.main()
