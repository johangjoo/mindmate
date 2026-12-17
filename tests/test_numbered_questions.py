"""Exercise interview question routing on synthetic, already-extracted PDF rows."""
from unittest import TestCase

from server.instruction_documents import numbered_results


def row(text, *, page=1, chunk=0, name="연습 자료.pdf", doc=0):
    return dict(name=name, doc_index=doc, page=page, chunk_index=chunk, text=text)


FIRST = "1 번 질문\n自己紹介をお願いします。\n자기소개를 부탁드립니다."
SECOND = "2 번 질문\n応募の動機は何ですか。\n지원 동기는 무엇인가요?"
ELEVENTH = "11 번 질문\nどんな本を読みましたか。\n무슨 책을 읽었나요?"
LAST = "48 번 질문\n質問はありますか。\n질문이 있나요?"


class NumberedQuestionTests(TestCase):
    def setUp(self):
        # A misleading reference and question 11 both precede the exact match for 1.
        self.rows = [
            row("6 번 질문에만 덧붙일 약력\n다른 자료", name="메모.pdf"),
            row(f"11 독서\n{ELEVENTH}\n11 번 답변\n독서 답변 원문", doc=1, page=4),
            row(f"01 자기소개\n{FIRST}\n1 번 답변\n자기소개 답변 원문\n"
                f"02 지원 동기\n{SECOND}\n2 번 답변\n지원 동기 답변 원문", doc=1, page=7),
            row(f"48 마무리\n{LAST}\n48 번 답변\n마무리 답변 원문", doc=1, page=32),
        ]

    def test_first_question_variants_return_only_the_bilingual_prompt(self):
        for query in ("一番", "イチバン", "いちばん", "이치방", "일 번", "1번 질문",
                      "질문 1", "１番の質問", "第一問", "제 1번", "1"):
            with self.subTest(query=query):
                result = numbered_results(self.rows, query)
                self.assertEqual(result, [dict(name="연습 자료.pdf", page=7, excerpt=FIRST)])

    def test_multidigit_numbers_do_not_match_by_suffix(self):
        for query, page, prompt in [("11번", 4, ELEVENTH), ("사십팔번", 32, LAST),
                                    ("四十八番", 32, LAST)]:
            with self.subTest(query=query):
                self.assertEqual(numbered_results(self.rows, query),
                                 [dict(name="연습 자료.pdf", page=page, excerpt=prompt)])
        self.assertEqual(numbered_results([self.rows[1]], "1번"), [])

    def test_missing_number_and_prose_reference_are_not_guesses(self):
        self.assertEqual(numbered_results(self.rows, "6번 질문"), [])
        self.assertEqual(numbered_results(self.rows, "3번"), [])
        self.assertIsNone(numbered_results([self.rows[0]], "6번 질문"))
        self.assertIsNone(numbered_results([row("모의 면접 평가 기준과 지원 절차")], "1번"))

    def test_ordinary_search_is_preserved(self):
        for query in ("가장 중요한 협업 질문", "1쪽", "1페이지의 평가 기준", "1ページ",
                      "一番大切なことは何ですか", "면접 질문 1개만 만들어 줘"):
            with self.subTest(query=query):
                self.assertIsNone(numbered_results(self.rows, query))

    def test_overlap_does_not_duplicate_a_prompt_or_include_an_answer(self):
        # The same question straddles overlapping search chunks from one page.
        rows = [
            row("01 자기소개\n1 번 질문\n自己紹介をお願い"),
            row(f"{FIRST}\n1 번 답변\n비공개 답변\n02 지원 동기\n{SECOND}", chunk=1),
        ]
        self.assertEqual(numbered_results(rows, "1번 질문"),
                         [dict(name="연습 자료.pdf", page=1, excerpt=FIRST)])

    def test_ruby_and_shared_answer_are_not_spoken_as_question_text(self):
        rows = [row("1 번 질문\nじこしょうかい\n自己紹介をお願いします。\n자기소개를 부탁드립니다.\n"
                    "1·2 번 통합 답변\n비공개 답변")]
        self.assertEqual(numbered_results(rows, "一番の質問をお願いします。"),
                         [dict(name="연습 자료.pdf", page=1, excerpt=FIRST)])

    def test_next_question_is_a_boundary_even_when_the_answer_is_absent(self):
        rows = [row(f"{FIRST}\n{SECOND}\n2 번 답변\n비공개 답변", name="A.pdf", page=3)]
        self.assertEqual(numbered_results(rows, "1번"), [dict(name="A.pdf", page=3, excerpt=FIRST)])
