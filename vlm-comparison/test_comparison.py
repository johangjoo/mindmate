"""Offline checks only: never loads model weights, calls a server, or opens a camera."""
import json
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import benchmark
from proactive.ysi_intent import parse_intent
from proactive.intent_protocol import validate_frames
from verify_snapshot import verify


class ComparisonTests(unittest.TestCase):
    def test_exact_source_hashes(self):
        verify()

    def test_replay_is_a_three_frame_ten_second_window(self):
        with patch.object(benchmark.time, 'time', return_value=100):
            frames = benchmark.request_frames(['first', 'middle', 'last'])
        self.assertEqual([f['timestamp'] for f in frames], [90, 95, 100])
        self.assertEqual([f['image'] for f in frames], ['first', 'middle', 'last'])
        validate_frames(frames)

    def test_invalid_or_extra_fields_are_not_accepted_as_a_decision(self):
        value = dict(past='reading', now='reading', intent='CONTINUING_ACTIVITY',
                     attention='FOCUSED', decision='WAIT', reason='book visible')
        self.assertIsNone(parse_intent(json.dumps(value)).error)
        self.assertIsNotNone(parse_intent(json.dumps({**value, 'extra': 'eighth field'})).error)
        self.assertIsNotNone(parse_intent('```json\n' + json.dumps(value) + '\n```').error)
        self.assertIsNotNone(parse_intent('{"now":').error)

    def test_person_count_must_be_removed_before_intent_parser(self):
        value = dict(past='phone', now='phone', intent='CONTINUING_ACTIVITY',
                     attention='CASUAL', decision='ASK_PERMISSION', reason='casual browsing', person_count=1)
        self.assertIsNotNone(parse_intent(json.dumps(value)).error)
        value.pop('person_count')
        self.assertIsNone(parse_intent(json.dumps(value)).error)

    def test_image_preparation_keeps_small_images_and_bounds_larger_ones(self):
        from PIL import Image
        for size, expected in [((640, 480), (640, 480)), ((1280, 720), (640, 360))]:
            with Image.new('RGB', size) as image:
                prepared = benchmark.fit_image(image)
                self.assertEqual(prepared.size, expected)
                self.assertEqual(image.size, size)
                prepared.close()

    def test_profile_forwards_generation_without_changing_arguments_or_result(self):
        observed = []
        output = SimpleNamespace(shape=(1, 125))
        class Model:
            def generate(self, **kwargs):
                observed.append(kwargs)
                return output
        sync = []
        torch = SimpleNamespace(cuda=SimpleNamespace(synchronize=lambda: sync.append(True)))
        metrics = {}
        inputs = SimpleNamespace(shape=(1, 100))
        with patch.dict(sys.modules, torch=torch):
            actual = benchmark.GenerateProbe(Model(), metrics).generate(input_ids=inputs, max_new_tokens=192, do_sample=False)
        self.assertIs(actual, output)
        self.assertEqual(observed, [dict(input_ids=inputs, max_new_tokens=192, do_sample=False)])
        self.assertEqual(metrics['output_tokens'], 25)
        self.assertEqual(metrics['input_tokens'], 100)
        self.assertEqual(len(sync), 2)


if __name__ == '__main__':
    unittest.main()
