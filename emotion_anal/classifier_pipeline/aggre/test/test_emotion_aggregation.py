from __future__ import annotations

import json
import unittest
from pathlib import Path

try:
    from emotion_anal.classifier_pipeline.aggre import (
        aggregate_daily_emotions,
        aggregate_monthly_emotions,
        aggregate_weekly_emotions,
        build_sentence_emotion_records,
        extract_top_emotions,
    )
except ModuleNotFoundError:
    import sys

    sys.path.append(str(Path(__file__).resolve().parents[4]))
    from emotion_anal.classifier_pipeline.aggre import (
        aggregate_daily_emotions,
        aggregate_monthly_emotions,
        aggregate_weekly_emotions,
        build_sentence_emotion_records,
        extract_top_emotions,
    )


TEST_CASES_PATH = Path(__file__).with_name("test_cases.json")


# JSON 테스트 케이스를 읽어 집계 함수별 검증 입력으로 사용한다.
def load_test_cases() -> dict:
    return json.loads(TEST_CASES_PATH.read_text(encoding="utf-8"))


# 감정 집계 유틸의 핵심 규칙을 함수 단위로 검증하는 테스트 모음이다.
class EmotionAggregationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cases = load_test_cases()

    # 문장별 감정 결과 레코드가 date/text/emotion 구조로 생성되는지 확인한다.
    def test_build_sentence_emotion_records(self) -> None:
        case = self.cases["build_sentence_records"]
        records = build_sentence_emotion_records(
            texts=case["texts"],
            emotions=case["emotions"],
            record_date=case["date"],
        )
        self.assertEqual(records, case["expected_records"])

    # 하루치 문장별 감정 결과가 올바른 count와 top_emotions로 집계되는지 확인한다.
    def test_aggregate_daily_emotions(self) -> None:
        case = self.cases["daily_basic"]
        daily = aggregate_daily_emotions(case["records"])
        self.assertEqual(daily["counts"], case["expected_counts"])
        self.assertEqual(daily["top_emotions"], case["expected_top_emotions"])
        self.assertEqual(daily["is_mixed"], case["expected_is_mixed"])
        self.assertEqual(daily["total_entries"], case["expected_total_entries"])

    # target_date를 주었을 때 해당 날짜 레코드만 일간 집계에 포함되는지 확인한다.
    def test_aggregate_daily_emotions_with_target_date(self) -> None:
        case = self.cases["daily_filter"]
        daily = aggregate_daily_emotions(case["records"], target_date=case["target_date"])
        self.assertEqual(daily["counts"], case["expected_counts"])
        self.assertEqual(daily["top_emotions"], case["expected_top_emotions"])
        self.assertEqual(daily["is_mixed"], case["expected_is_mixed"])
        self.assertEqual(daily["total_entries"], case["expected_total_entries"])

    # 여러 일간 집계를 합쳤을 때 주간 count와 총 문장 수가 맞는지 확인한다.
    def test_aggregate_weekly_emotions(self) -> None:
        case = self.cases["weekly_basic"]
        weekly = aggregate_weekly_emotions(
            case["daily_aggregates"],
            week_start=case["week_start"],
            week_end=case["week_end"],
        )
        self.assertEqual(weekly["counts"], case["expected_counts"])
        self.assertEqual(weekly["top_emotions"], case["expected_top_emotions"])
        self.assertEqual(weekly["is_mixed"], case["expected_is_mixed"])
        self.assertEqual(weekly["total_entries"], case["expected_total_entries"])
        self.assertEqual(weekly["source_days"], case["expected_source_days"])

    # 여러 주간 집계를 합쳤을 때 월간 count와 총 문장 수가 맞는지 확인한다.
    def test_aggregate_monthly_emotions(self) -> None:
        case = self.cases["monthly_basic"]
        monthly = aggregate_monthly_emotions(case["weekly_aggregates"], month=case["month"])
        self.assertEqual(monthly["counts"], case["expected_counts"])
        self.assertEqual(monthly["top_emotions"], case["expected_top_emotions"])
        self.assertEqual(monthly["is_mixed"], case["expected_is_mixed"])
        self.assertEqual(monthly["total_entries"], case["expected_total_entries"])
        self.assertEqual(monthly["source_weeks"], case["expected_source_weeks"])

    # 공동 1등과 공동 2등은 모두 포함되도록 상위 감정을 추출하는지 확인한다.
    def test_extract_top_emotions_tie_break(self) -> None:
        case = self.cases["top_tie_break"]
        top_emotions = extract_top_emotions(case["counts"])
        self.assertEqual(top_emotions, case["expected_top_emotions"])

    # 공동 1등과 공동 2등을 모두 포함한 결과가 4개 이상이면 혼합 상태로 본다.
    def test_aggregate_daily_emotions_marks_mixed_state(self) -> None:
        case = self.cases["daily_mixed"]
        daily = aggregate_daily_emotions(case["records"])
        self.assertEqual(daily["top_emotions"], case["expected_top_emotions"])
        self.assertEqual(daily["is_mixed"], case["expected_is_mixed"])

    # 정의되지 않은 감정 라벨은 레코드 생성 단계에서 바로 거부되는지 확인한다.
    def test_build_sentence_emotion_records_rejects_invalid_emotion(self) -> None:
        case = self.cases["invalid_emotion"]
        with self.assertRaises(ValueError):
            build_sentence_emotion_records(
                texts=case["texts"],
                emotions=case["emotions"],
                record_date=case["date"],
            )


if __name__ == "__main__":
    unittest.main()
