"""Synthetic utterances only."""
from unittest import TestCase

from src.document_numbers import requested_question


class DocumentNumberTests(TestCase):
    def test_single_number_requests(self):
        for phrase in (
            "20", "20번", "20번으로", "이십 번", "20번으로 해줘", "20번 질문을 일본어로 읽어줘.",
            "문서의 20번 질문", "제20번", "20번 다시", "문서에서 20번 질문 찾아줘",
            "20번 면접 질문 부탁해", "스무 번째 질문", "２０番の質問を読んでください。",
            "二十番", "にじゅうばん", "ニジュウバン", "第20問", "PDF의 20번 질문",
            "20번 질문해 봐", "20번 해줄래?", "그럼 20번", "이십 번 질문해 주세요",
            "20번 질문 줘", "20번 주세요", "20번 부탁할게",
            "그럼, 20번.", "“20번”", "20번, 다시 읽어줘!", "20번 질문 원문 그대로 읽어줘",
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(requested_question(phrase), 20)

    def test_forms_and_bounds(self):
        for phrase, number in (
            ("1", 1), ("999번", 999), ("제 002 번", 2), ("Q12", 12), ("일 번", 1),
            ("이 번", 2), ("구십구 번", 99), ("사십팔 번", 48), ("四十八番", 48),
            ("じゅうに", 12), ("ジュウニの質問", 12), ("にじゅうに", 22), ("しちばん", 7),
            ("첫 번째", 1), ("열두 번째 질문", 12), ("이치방", 1), ("니방", 2),
            ("쥬니방", 12), ("이 번 질문", 2), ("십이번 질문", 12), ("십", 10),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(requested_question(phrase), number)

    def test_ambiguous_and_non_number_queries(self):
        for phrase in (
            "", "0", "000", "1000번", "이 질문", "이 문제", "질문이", "이 질문을 읽어줘", "이", "네",
            "일", "주방", "일반", "한 번 더", "20쪽", "20페이지", "20ページ", "20분", "2시 10분",
            "질문 20개", "20번 반복", "1, 2번", "1 2번", "1.2번", "1번 2번", "1번과 2번",
            "20번 내 답변 분석해줘", "20번 질문의 주제", "진석아 오늘 20번 버스 타니?",
            "이번 질문", "이번에는", "이번 면접 질문", "이번 문제", "진석아 20번",
            "면접 질문 1개만 만들어 줘", "一番大切なことは何ですか", "12番の回答を分析してください",
        ):
            with self.subTest(phrase=phrase):
                self.assertIsNone(requested_question(phrase))
