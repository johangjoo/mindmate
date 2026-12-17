import io
import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from profile_backend import (ForwardProfiler, RecordingProcessor, json_safe, main, measurement_failure,
                             sanitized_result, store_run, summary, write_result)


class Clock:
    def __init__(self): self.value = 0.0
    def __call__(self): return self.value


class Handle:
    def __init__(self, hooks, fn): self.hooks, self.fn = hooks, fn
    def remove(self): self.hooks.remove(self.fn)


class Module:
    def __init__(self, body=lambda **kwargs: None, fail_registration=False):
        self.body, self.pre, self.post = body, [], []
        self.fail_registration = fail_registration
    def register_forward_pre_hook(self, fn, *, with_kwargs):
        self.pre.append(fn)
        return Handle(self.pre, fn)
    def register_forward_hook(self, fn, *, with_kwargs, always_call):
        if self.fail_registration: raise RuntimeError('registration_error')
        self.post.append(fn)
        return Handle(self.post, fn)
    def __call__(self, **kwargs):
        result = None
        for hook in list(self.pre): hook(self, (), kwargs)
        try:
            result = self.body(**kwargs)
            return result
        finally:
            for hook in list(self.post): hook(self, (), kwargs, result)


class ProfileTests(unittest.TestCase):
    def setup_modules(self):
        clock = Clock()
        def vision_body(**kwargs): clock.value += 2
        vision = Module(vision_body)
        calls = []
        def forward(**kwargs):
            if not calls:
                clock.value += 1
                vision()
                clock.value += 3
            else:
                clock.value += .5
            calls.append(True)
            return 'unchanged-output'
        outer = Module(forward)
        outer.model = SimpleNamespace(visual=vision)
        return outer, vision, clock

    def test_first_forward_decode_and_vision_overlap(self):
        outer, vision, clock = self.setup_modules()
        sync = []
        profiler = ForwardProfiler(outer, lambda: sync.append(True), clock)
        with profiler:
            self.assertEqual(outer(use_cache=True), 'unchanged-output')
            outer(use_cache=True)
            outer(use_cache=True)
        result = profiler.result()
        self.assertEqual(result['first_forward_s'], 6)
        self.assertEqual(result['subsequent_forward_s_total'], 1)
        self.assertEqual(result['subsequent_forward_s'], [.5, .5])
        self.assertEqual(result['vision_s_total'], 2)
        self.assertEqual(result['vision_within_first_forward_s'], 2)
        self.assertEqual(result['forward_calls'], 3)
        self.assertEqual(result['synchronization_calls'], 8)
        self.assertIs(result['first_forward_use_cache_argument'], True)
        self.assertEqual(result['incomplete_intervals'], 0)
        self.assertEqual((outer.pre, outer.post, vision.pre, vision.post), ([], [], [], []))

    def test_hooks_restored_on_forward_exception(self):
        outer, vision, clock = self.setup_modules()
        def fail(**kwargs): raise ValueError('bad')
        outer.body = fail
        with self.assertRaises(ValueError):
            with ForwardProfiler(outer, lambda: None, clock): outer()
        self.assertEqual((outer.pre, outer.post, vision.pre, vision.post), ([], [], [], []))

    def test_partial_hook_registration_restored(self):
        outer, vision, clock = self.setup_modules()
        vision.fail_registration = True
        with self.assertRaises(RuntimeError):
            with ForwardProfiler(outer, lambda: None, clock): pass
        self.assertEqual((outer.pre, outer.post, vision.pre, vision.post), ([], [], [], []))

    def test_real_torch_cpu_module_hooks_and_cleanup(self):
        import torch
        class Visual(torch.nn.Module):
            def forward(self, value): return value + 1
        class Outer(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.model = torch.nn.Module()
                self.model.visual = Visual()
            def forward(self, value, use_cache=True): return self.model.visual(value) * 2
        outer = Outer()
        profiler = ForwardProfiler(outer, lambda: None)
        with profiler:
            self.assertEqual(outer(torch.tensor(1), use_cache=True).item(), 4)
        self.assertEqual(profiler.result()['forward_calls'], 1)
        self.assertEqual(profiler.result()['vision_calls'], 1)
        self.assertTrue(profiler.result()['first_forward_use_cache_argument'])
        self.assertFalse(outer._forward_hooks)
        self.assertFalse(outer._forward_pre_hooks)
        self.assertFalse(outer.model.visual._forward_hooks)

    def test_processor_preserves_identity_and_records_only_shapes_grid(self):
        grid = SimpleNamespace(shape=(3, 3), tolist=lambda: [[1, 2, 3]]*3)
        tensor = SimpleNamespace(shape=(1, 99))
        output = dict(input_ids=tensor, image_grid_thw=grid)
        original = lambda *args, **kwargs: output
        wrapper = RecordingProcessor(original)
        self.assertIs(wrapper(text=['private'], images=['private']), output)
        self.assertEqual(wrapper.records[0]['tensor_shapes']['input_ids'], [1, 99])
        self.assertEqual(wrapper.records[0]['image_grid_thw'], [[1,2,3]]*3)
        self.assertNotIn('private', json.dumps(wrapper.records))

    def test_sanitizer_omits_observations_and_predictions(self):
        self.assertEqual(sanitized_result(dict(valid=True, allowed=False, now='private', prediction={'secret':'x'}, raw='private', generation_s=1)),
                         dict(valid=True, allowed=False, generation_s=1))

    def test_fatal_inference_and_missing_metrics_are_distinct_from_output_errors(self):
        row = dict(generation_s=1.0, input_tokens=100, output_tokens=20, error=None)
        self.assertIsNone(measurement_failure(row, False))
        for error in ('invalid_model_output', 'output_limit'):
            self.assertIsNone(measurement_failure(dict(row, valid=False, error=error), False))
        self.assertEqual(measurement_failure(dict(row, error='inference_error'), False), 'inference_error')
        for field in ('generation_s', 'input_tokens', 'output_tokens'):
            missing = dict(row)
            missing.pop(field)
            self.assertIsNotNone(measurement_failure(missing, False))
            self.assertIsNotNone(measurement_failure(dict(row, **{field: None}), False))
            self.assertIsNotNone(measurement_failure(dict(row, **{field: True}), False))

    def test_profile_requires_observed_forward_vision_and_complete_intervals(self):
        row = dict(generation_s=1.0, input_tokens=100, output_tokens=20, error=None,
                   profile=dict(forward_calls=3, vision_calls=1, incomplete_intervals=0))
        self.assertIsNone(measurement_failure(row, True))
        for update in (dict(forward_calls=0), dict(vision_calls=0), dict(incomplete_intervals=1)):
            self.assertIsNotNone(measurement_failure(dict(row, profile=dict(row['profile'], **update)), True))
        without_profile = dict(row)
        without_profile.pop('profile')
        self.assertEqual(measurement_failure(without_profile, True), 'missing_profile')

    def test_failed_run_is_saved_with_prior_partial_results(self):
        row = dict(sample_index=0, valid=True, generation_s=1.0, input_tokens=100, output_tokens=20, error=None)
        report = dict(status='running', profile_enabled=False, runs=[])
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'result.json'
            self.assertTrue(store_run(report, row, target))
            failed = dict(row, sample_index=1, valid=False, error='inference_error', output_tokens=None)
            self.assertFalse(store_run(report, failed, target))
            saved = json.loads(target.read_text())
            self.assertEqual(saved['status'], 'failed')
            self.assertEqual(saved['failure_code'], 'inference_error')
            self.assertEqual(saved['failed_sample_index'], 1)
            self.assertEqual(len(saved['runs']), 2)
            self.assertIsNone(saved['runs'][1]['output_tokens'])

    def test_cli_exit_status_for_swallowed_inference_and_profile_failures(self):
        from PIL import Image
        baseline = dict(valid=False, allowed=None, error='invalid_model_output', generation_s=1.0,
                        input_tokens=100, output_tokens=20)
        cases = [(dict(baseline, error='inference_error'), False, 1),
                 (dict(baseline, output_tokens=None), False, 1),
                 (baseline, True, 1), (baseline, False, 0)]
        class Backend:
            def __init__(self, path): self.model = self.processor = None
            def load(self):
                self.model = Module()
                self.model.model = SimpleNamespace(visual=Module())
                self.processor = SimpleNamespace()
        cuda = SimpleNamespace(is_available=lambda: True, synchronize=lambda: None,
            reset_peak_memory_stats=lambda: None, memory_allocated=lambda: 1,
            max_memory_allocated=lambda: 2, max_memory_reserved=lambda: 3)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'source'
            (source/'proactive').mkdir(parents=True)
            (source/'proactive/vlm_benchmark.py').write_text('')
            fixtures=root/'fixtures'
            fixtures.mkdir()
            for i in range(3):
                with Image.new('RGB', (32, 32)) as image: image.save(fixtures/f'{i}.jpg')
            for result, profiled, expected in cases:
                with self.subTest(profile=profiled, error=result['error'], tokens=result['output_tokens']):
                    runner=SimpleNamespace(infer=lambda variant, frames: result)
                    modules={'torch': SimpleNamespace(cuda=cuda), 'proactive': ModuleType('proactive'),
                             'proactive.vlm_server': SimpleNamespace(QwenBackend=Backend),
                             'proactive.vlm_benchmark': SimpleNamespace(BenchmarkRunner=lambda backend: runner)}
                    output=root/'result.json'
                    args=['--source-root',str(source),'--model',str(root),'--fixture-dir',str(fixtures),
                          '--output',str(output),'--repeat','0'] + (['--profile'] if profiled else [])
                    with patch.dict(sys.modules, modules), patch.object(sys, 'path', list(sys.path)), \
                         patch('profile_backend.environment', return_value={}), \
                         patch('profile_backend.model_metadata', return_value={}), \
                         patch('sys.stdout', new=io.StringIO()):
                        self.assertEqual(main(args), expected)
                    saved=json.loads(output.read_text())
                    self.assertEqual(saved['status'], 'failed' if expected else 'complete')
                    self.assertEqual(len(saved['runs']), 1)

    def test_numpy_serialization_and_nonfinite_rejection(self):
        import numpy as np
        value = json_safe(dict(f=np.float32(1.5), i=np.int64(4), b=np.bool_(True), grid=np.array([[1,2,3]])))
        self.assertEqual(json.loads(json.dumps(value, allow_nan=False)), dict(f=1.5, i=4, b=True, grid=[[1,2,3]]))
        with self.assertRaises(ValueError): json_safe(np.float64('nan'))
        with self.assertRaises(ValueError): json_safe(float('inf'))
        with self.assertRaises(TypeError): json_safe(object())

    def test_atomic_progress_result_and_summary_first_separation(self):
        runs=[dict(valid=True, generation_s=t) for t in (10,2,3,4)]
        result=summary(runs)
        self.assertEqual(result['all_including_first']['generation_s']['mean'], 4.75)
        self.assertEqual(result['subsequent_only']['generation_s']['mean'], 3)
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'result.json'
            write_result(target, dict(status='running', summary=result))
            write_result(target, dict(status='complete'))
            self.assertEqual(json.loads(target.read_text())['status'], 'complete')
            self.assertFalse(target.with_name('result.json.tmp').exists())


if __name__ == '__main__': unittest.main()
