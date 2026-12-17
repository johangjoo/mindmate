import hashlib
import json
import math
import unittest

from proactive.ysi_score import (
    FREQUENCY_LEVELS, SCORE_INTENT_PROMPT, SCORE_PROMPT_SHA256, SCORE_YSI_REF,
    THRESHOLDS, evaluate, evaluate_frequency, parse_v3, valid_score,
)


def prediction(**changes):
    return dict(past='browsing phone casually', now='resting on sofa', intent='RESTING',
                attention='CASUAL', decision='WAIT', reason='supported posture away from tools',
                score=.72) | changes


class ScorePolicyTests(unittest.TestCase):
    def test_prompt_and_frequency_mapping_match_pinned_source(self):
        self.assertEqual(SCORE_YSI_REF, 'f89780c73cd83099f151e559195492153a4b542c')
        digest = hashlib.sha256(SCORE_INTENT_PROMPT.encode('utf-8')).hexdigest()
        self.assertEqual(digest, '71d13a51a5498ff943207ff8c75ddb94efe63b8a35345f83690728e43cae1d8a')
        self.assertEqual(SCORE_PROMPT_SHA256, digest)
        self.assertEqual(FREQUENCY_LEVELS,
                         {'frequent': 'high', 'occasional': 'medium', 'when_needed': 'low'})

    def test_inclusive_threshold_boundaries_and_no_clamping(self):
        for frequency, level in FREQUENCY_LEVELS.items():
            threshold = {'high': .55, 'medium': .70, 'low': .85}[level]
            self.assertEqual(THRESHOLDS[level], threshold)
            with self.subTest(frequency=frequency):
                self.assertFalse(evaluate_frequency(math.nextafter(threshold, 0), 'CASUAL', frequency).allowed)
                self.assertTrue(evaluate_frequency(threshold, 'CASUAL', frequency).allowed)
                self.assertTrue(evaluate_frequency(math.nextafter(threshold, 1), 'CASUAL', frequency).allowed)
                self.assertFalse(evaluate_frequency(0, 'CASUAL', frequency).allowed)
                self.assertTrue(evaluate_frequency(1, 'CASUAL', frequency).allowed)
                self.assertEqual(evaluate_frequency(threshold, 'CASUAL', frequency).threshold, threshold)

    def test_bad_scores_fail_closed_for_every_frequency(self):
        values = [True, False, None, '0.7', '', [], {}, math.nan, math.inf, -math.inf,
                  -.001, 1.001, 10**1000]
        for value in values:
            self.assertFalse(valid_score(value))
            for frequency in FREQUENCY_LEVELS:
                with self.subTest(type=type(value).__name__, frequency=frequency):
                    result = evaluate_frequency(value, 'CASUAL', frequency)
                    self.assertIsNone(result.passed)
                    self.assertFalse(result.allowed)
                    self.assertEqual(result.reason, '개입 적합도 점수 오류')

    def test_attention_quality_and_numeric_pass_are_separate(self):
        for attention, reason in [('FOCUSED', '집중 중'), ('UNKNOWN', '활동 식별 불가'),
                                  (None, '활동 식별 불가'), ('RESTING', '활동 식별 불가')]:
            result = evaluate(1, attention)
            self.assertTrue(result.passed)
            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, reason)
        quality = evaluate(1, 'CASUAL', block_reason='관측 설명 길이 오류')
        self.assertTrue(quality.passed)
        self.assertFalse(quality.allowed)
        self.assertEqual(quality.reason, '관측 설명 길이 오류')
        self.assertEqual(evaluate(.2, 'CASUAL').reason, '점수 미달')
        for invalid in ('', 'high', None, {}, True):
            with self.assertRaises(ValueError):
                evaluate_frequency(.9, 'CASUAL', invalid)


class ScoreParserTests(unittest.TestCase):
    def test_wait_does_not_override_score_and_original_fields_are_preserved(self):
        value = prediction(now='  resting on sofa  ')
        parsed, candidate, issues = parse_v3(json.dumps(value))
        self.assertEqual(parsed, value)
        self.assertTrue(candidate)
        self.assertEqual(parsed['decision'], 'WAIT')
        self.assertIn('review_rest_wait', issues)
        self.assertTrue(evaluate_frequency(parsed['score'], parsed['attention'], 'frequent').allowed)
        self.assertTrue(evaluate_frequency(parsed['score'], parsed['attention'], 'occasional').allowed)
        self.assertFalse(evaluate_frequency(parsed['score'], parsed['attention'], 'when_needed').allowed)
        self.assertNotIn('person_count', parsed)

    def test_no_threshold_is_applied_by_candidate_parser(self):
        for score in (0, .54, .55, .70, .85, 1):
            self.assertTrue(parse_v3(json.dumps(prediction(score=score)))[1])
        for attention in ('FOCUSED', 'UNKNOWN'):
            parsed, candidate, _ = parse_v3(json.dumps(prediction(score=1, attention=attention)))
            self.assertFalse(candidate)
            self.assertEqual(parsed['score'], 1)

    def test_exact_fields_enums_types_and_response_sizes(self):
        bad = [None, [], {}, prediction(score=True), prediction(score='0.72'),
               prediction(score=math.nan), prediction(score=math.inf), prediction(score=-.1),
               prediction(score=1.1), prediction(attention='RELAXED'), prediction(intent=[]),
               prediction(decision=True), prediction(person_count=1), prediction(now=' '),
               prediction(reason=3), prediction(past='x'*501)]
        bad += [{key: value for key, value in prediction().items() if key != missing}
                for missing in prediction()]
        for value in bad:
            with self.subTest(value=str(value)[:80]), self.assertRaises(ValueError):
                parse_v3(json.dumps(value))
        duplicate = json.dumps(prediction())[:-1] + ',"score":0.9}'
        for raw in (duplicate, None, '```json\n{}\n```', '{} trailing', 'x'*16001,
                    '['*1000 + ']'*1000):
            with self.subTest(raw=str(raw)[:60]), self.assertRaises(ValueError):
                parse_v3(raw)

    def test_upstream_word_length_issues_preserve_output_but_block_candidate(self):
        for field, limit in (('past', 8), ('now', 8), ('reason', 10)):
            within = prediction(**{field: ' '.join(['word']*limit)})
            self.assertTrue(parse_v3(json.dumps(within))[1])
            value = prediction(**{field: ' '.join(['word']*(limit+1))})
            parsed, candidate, issues = parse_v3(json.dumps(value))
            self.assertEqual(parsed, value)
            self.assertFalse(candidate)
            self.assertIn('length_contract', issues)
            self.assertFalse(evaluate_frequency(parsed['score'], parsed['attention'],
                             block_reason='관측 설명 길이 오류').allowed)


if __name__ == '__main__':
    unittest.main()
