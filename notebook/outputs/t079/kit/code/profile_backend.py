"""Isolated replay of the current BenchmarkRunner; never starts product services.

--repeat means repeats AFTER the first measured invocation (default: 1 + 3).
Profile hooks synchronize CUDA at nested module boundaries. Their wall times
include instrumentation overhead; vision is INSIDE first_forward, not additive.
No observations, predictions, image pixels, or decoded text are persisted.
"""
import argparse
from contextlib import nullcontext
import hashlib
import importlib.metadata
import json
import math
import numbers
from pathlib import Path
import platform
import statistics
import sys
import time


def json_safe(value):
    """Convert numerical scalar/container metadata, rejecting non-finite values."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        value = float(value)
        if not math.isfinite(value):
            raise ValueError('non_finite_metadata')
        return value
    if isinstance(value, dict):
        if any(not isinstance(k, str) for k in value):
            raise TypeError('non_string_metadata_key')
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_safe(v) for v in value]
    if type(value).__module__.split('.')[0] == 'numpy':
        return json_safe(value.tolist() if hasattr(value, 'tolist') else value.item())
    raise TypeError('unsupported_metadata_type:' + type(value).__name__)


def write_result(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(json_safe(value), ensure_ascii=False, indent=2,
                                    allow_nan=False) + '\n', encoding='utf-8')
    temporary.replace(path)


class ForwardProfiler:
    """Measure the outer LM forward and model.model.visual using removable hooks."""
    def __init__(self, model, synchronize, clock=time.perf_counter):
        self.model = model
        self.vision = model.model.visual
        self.synchronize, self.clock = synchronize, clock
        self.handles, self.forward_stack, self.vision_stack = [], [], []
        self.forwards, self.visions = [], []
        self.next_forward_index = 0
        self.sync_calls = 0
        self.first_forward_use_cache = None

    def sync(self):
        self.synchronize()
        self.sync_calls += 1

    def forward_pre(self, module, args, kwargs):
        self.sync()
        index = self.next_forward_index
        self.next_forward_index += 1
        if index == 0:
            value = kwargs.get('use_cache')
            self.first_forward_use_cache = value if type(value) is bool else None
        self.forward_stack.append((index, self.clock()))

    def forward_post(self, module, args, kwargs, output):
        if not self.forward_stack:
            return
        self.sync()
        index, started = self.forward_stack.pop()
        self.forwards.append(dict(index=index, seconds=self.clock()-started))

    def vision_pre(self, module, args, kwargs):
        self.sync()
        parent = self.forward_stack[-1][0] if self.forward_stack else None
        self.vision_stack.append((parent, self.clock()))

    def vision_post(self, module, args, kwargs, output):
        if not self.vision_stack:
            return
        self.sync()
        parent, started = self.vision_stack.pop()
        self.visions.append(dict(parent_forward=parent, seconds=self.clock()-started))

    def __enter__(self):
        try:
            self.handles.append(self.model.register_forward_pre_hook(self.forward_pre, with_kwargs=True))
            self.handles.append(self.model.register_forward_hook(self.forward_post, with_kwargs=True, always_call=True))
            self.handles.append(self.vision.register_forward_pre_hook(self.vision_pre, with_kwargs=True))
            self.handles.append(self.vision.register_forward_hook(self.vision_post, with_kwargs=True, always_call=True))
        except BaseException:
            self.close()
            raise
        return self

    def close(self):
        errors = []
        while self.handles:
            try:
                self.handles.pop().remove()
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise RuntimeError('hook_cleanup_failed') from errors[0]

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def result(self):
        forwards = sorted(self.forwards, key=lambda item: item['index'])
        first = next((f['seconds'] for f in forwards if f['index'] == 0), None)
        later = [f['seconds'] for f in forwards if f['index'] != 0]
        return dict(first_forward_s=first, subsequent_forward_s_total=sum(later),
                    subsequent_forward_s=later, forward_calls=len(forwards),
                    vision_s_total=sum(v['seconds'] for v in self.visions),
                    vision_within_first_forward_s=sum(v['seconds'] for v in self.visions if v['parent_forward'] == 0),
                    vision_calls=len(self.visions), first_forward_use_cache_argument=self.first_forward_use_cache,
                    incomplete_intervals=len(self.forward_stack)+len(self.vision_stack),
                    synchronization_calls=self.sync_calls,
                    timing_note='vision is nested in first_forward; do not add them. Nested CUDA synchronizations add overhead that is not subtracted.')


class RecordingProcessor:
    """Record CPU-side input shapes/grid while forwarding the exact processor call."""
    def __init__(self, processor):
        self.processor, self.records = processor, []

    def __getattr__(self, name):
        return getattr(self.processor, name)

    def __call__(self, *args, **kwargs):
        inputs = self.processor(*args, **kwargs)
        record = dict(tensor_shapes={key: list(value.shape) for key, value in inputs.items() if hasattr(value, 'shape')})
        grid = inputs.get('image_grid_thw')
        if grid is not None:
            record['image_grid_thw'] = grid.tolist()
        self.records.append(json_safe(record))
        return inputs


RESULT_KEYS = ('valid', 'allowed', 'error', 'generation_s', 'preprocess_s', 'postprocess_s',
               'setup_s', 'input_tokens', 'output_tokens', 'run_index', 'model_loaded_for_request',
               'prompt_sha256', 'request_prompt_sha256', 'config', 'ysi_ref', 'reminder_enabled', 'issues')


def sanitized_result(result):
    return json_safe({key: result[key] for key in RESULT_KEYS if key in result})


def measurement_failure(row, profile_enabled):
    """Invalid model JSON is measurable; a failed inference/setup is not."""
    if row.get('error') == 'inference_error':
        return 'inference_error'
    duration = row.get('generation_s')
    if (not isinstance(duration, numbers.Real) or isinstance(duration, bool)
            or not math.isfinite(duration) or duration < 0):
        return 'missing_or_invalid_generation_s'
    for field in ('input_tokens', 'output_tokens'):
        value = row.get(field)
        if not isinstance(value, numbers.Integral) or isinstance(value, bool) or value < 0:
            return 'missing_or_invalid_' + field
    if profile_enabled:
        profile = row.get('profile')
        if not isinstance(profile, dict):
            return 'missing_profile'
        for field in ('forward_calls', 'vision_calls'):
            if type(profile.get(field)) is not int or profile[field] <= 0:
                return 'profile_' + field + '_not_observed'
        if type(profile.get('incomplete_intervals')) is not int or profile['incomplete_intervals'] != 0:
            return 'profile_incomplete_intervals'
    return None


def store_run(report, row, path):
    """Persist every partial run, and return false for a failed measurement."""
    report['runs'].append(json_safe(row))
    report['summary'] = summary(report['runs'])
    reason = measurement_failure(row, report['profile_enabled'])
    if reason:
        report.update(status='failed', failure_code=reason,
                      failed_sample_index=row['sample_index'])
    write_result(path, report)
    return reason is None


def summary(runs):
    fields = ('generation_s', 'preprocess_s', 'postprocess_s', 'setup_s', 'infer_wall_s')
    def summarize(rows):
        result = {'runs': len(rows), 'valid_runs': sum(row.get('valid') is True for row in rows)}
        for field in fields:
            values = [row[field] for row in rows if isinstance(row.get(field), numbers.Real)
                      and not isinstance(row.get(field), bool) and math.isfinite(row[field])]
            if values:
                result[field] = dict(samples=len(values), mean=statistics.mean(values),
                                     median=statistics.median(values), minimum=min(values), maximum=max(values))
        return result
    return dict(all_including_first=summarize(runs), subsequent_only=summarize(runs[1:]))


def small_file_hashes(folder, names):
    return {name: hashlib.sha256((folder/name).read_bytes()).hexdigest()
            for name in names if (folder/name).is_file()}


def environment(torch):
    packages = {}
    for name in ('torch', 'torchvision', 'transformers', 'bitsandbytes', 'accelerate',
                 'tokenizers', 'safetensors', 'numpy', 'Pillow'):
        try:
            packages[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            packages[name] = None
    properties = torch.cuda.get_device_properties(0)
    return dict(python=platform.python_version(), platform=platform.platform(), packages=packages,
                torch_cuda=torch.version.cuda, compiled_arches=torch.cuda.get_arch_list(),
                gpu=properties.name, capability=[properties.major, properties.minor],
                vram_bytes=properties.total_memory, intraop_threads=torch.get_num_threads(),
                interop_threads=torch.get_num_interop_threads())


def model_metadata(model):
    text_config = getattr(model.config, 'text_config', model.config)
    quantization = getattr(model.config, 'quantization_config', None)
    quantization = quantization.to_dict() if hasattr(quantization, 'to_dict') else quantization
    if isinstance(quantization, dict):
        quantization = {key: str(value) if not isinstance(value, (str, int, float, bool, type(None), list, dict)) else value
                        for key, value in quantization.items()}
    return dict(model_class=type(model).__name__, device=str(model.device), dtype=str(model.dtype),
                hf_device_map={str(k): str(v) for k, v in getattr(model, 'hf_device_map', {}).items()},
                parameter_devices=sorted({str(p.device) for p in model.parameters()}),
                is_loaded_in_4bit=bool(getattr(model, 'is_loaded_in_4bit', False)),
                linear4bit_modules=sum(type(module).__name__ == 'Linear4bit' for module in model.modules()),
                quantization_config=quantization,
                configured_attention=getattr(model.config, '_attn_implementation', None),
                text_attention=getattr(text_config, '_attn_implementation', None),
                vision_attention=getattr(getattr(model.config, 'vision_config', None), '_attn_implementation', None),
                text_use_cache=getattr(text_config, 'use_cache', None),
                generation_use_cache=getattr(model.generation_config, 'use_cache', None))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--fixture-dir', type=Path, required=True)
    parser.add_argument('--variant', choices=('v1', 'v2', 'j', 'v2_legacy'), default='v2_legacy')
    parser.add_argument('--repeat', type=int, default=3, help='Measured repeats after the first measured call')
    parser.add_argument('--profile', action='store_true')
    args = parser.parse_args(argv)
    if not 0 <= args.repeat <= 20:
        parser.error('--repeat must be between 0 and 20')
    source = args.source_root.resolve()
    if not (source/'proactive/vlm_benchmark.py').is_file():
        parser.error('--source-root must contain proactive/vlm_benchmark.py')
    sys.path.insert(0, str(source))
    report = dict(schema=1, status='starting', stage='fixtures', variant=args.variant, profile_enabled=args.profile,
                  first_call_included=True, repeat_after_first=args.repeat, runs=[],
                  privacy='No observations, predictions, decoded text, or image pixels saved.',
                  timing_note='Direct local replay; no capture wait, HTTP, application, or database. Processor metadata recording adds minor overhead; profile=True adds nested synchronization overhead.')
    images, backend = [], None
    original_processor = None
    write_result(args.output, report)
    try:
        from PIL import Image
        names = ['0.jpg', '1.jpg', '2.jpg']
        report['fixtures'] = []
        for name in names:
            path = args.fixture_dir/name
            with Image.open(path) as image:
                if image.format != 'JPEG' or max(image.size) > 640 or min(image.size) < 32:
                    raise ValueError('invalid_fixture_jpeg_dimensions')
                converted = image.convert('RGB')
            images.append(converted)
            report['fixtures'].append(dict(name=name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                           size=list(converted.size)))
        frames = [dict(image=image, timestamp=float(index*5)) for index, image in enumerate(images)]
        if args.variant == 'v1':
            frames = frames[-1:]
        report['capture_timestamps'] = [f['timestamp'] for f in frames]
        report['stage'] = 'imports_and_environment'
        import torch
        from proactive.vlm_server import QwenBackend
        from proactive.vlm_benchmark import BenchmarkRunner
        if not torch.cuda.is_available():
            raise RuntimeError('CUDA_required')
        report['environment'] = environment(torch)
        report['source_sha256'] = small_file_hashes(source/'proactive',
            ('vlm_server.py', 'vlm_benchmark.py', 'benchmark_protocol.py', 'ysi_intent.py', 'intent_protocol.py'))
        report['model_config_sha256'] = small_file_hashes(args.model,
            ('config.json', 'generation_config.json', 'preprocessor_config.json', 'tokenizer_config.json', 'chat_template.json'))
        backend = QwenBackend(str(args.model))
        report['stage'] = 'model_load'
        torch.cuda.synchronize()
        load_start = time.perf_counter()
        backend.load()
        torch.cuda.synchronize()
        report['model_load_s'] = time.perf_counter()-load_start
        report['stage'] = 'model_metadata'
        report['model'] = model_metadata(backend.model)
        original_processor = backend.processor
        recorder = RecordingProcessor(original_processor)
        backend.processor = recorder
        runner = BenchmarkRunner(backend)
        if args.variant == 'v1':
            from transformers import AutoProcessor
            recorder = RecordingProcessor(AutoProcessor.from_pretrained(
                str(args.model), local_files_only=True, min_pixels=4096, max_pixels=196608))
            runner.processors['v1'] = recorder
        report['status'] = 'running'
        write_result(args.output, report)
        print(json.dumps(dict(event='model_loaded', seconds=report['model_load_s'])), flush=True)
        for index in range(args.repeat+1):
            report['stage'] = 'inference'
            report['active_sample_index'] = index
            recorder.records.clear()
            torch.cuda.synchronize()
            torch.cuda.reset_peak_memory_stats()
            before = torch.cuda.memory_allocated()
            profiler = ForwardProfiler(backend.model, torch.cuda.synchronize) if args.profile else None
            started = time.perf_counter()
            with profiler if profiler is not None else nullcontext():
                result = runner.infer(args.variant, frames)
            torch.cuda.synchronize()
            row = dict(sanitized_result(result), sample_index=index,
                       first_after_load=index == 0, infer_wall_s=time.perf_counter()-started,
                       allocated_before_bytes=before,
                       peak_allocated_bytes=torch.cuda.max_memory_allocated(),
                       peak_reserved_bytes=torch.cuda.max_memory_reserved(),
                       processor=list(recorder.records))
            if profiler is not None:
                row['profile'] = profiler.result()
            measurement_ok = store_run(report, row, args.output)
            print(json.dumps({k: row.get(k) for k in ('sample_index','first_after_load','valid','error','generation_s','input_tokens','output_tokens')}, allow_nan=False), flush=True)
            if not measurement_ok:
                print(json.dumps(dict(event='failed', reason=report['failure_code'], sample_index=index)), flush=True)
                return 1
        report['status'] = 'complete'
        report['stage'] = 'complete'
        report.pop('active_sample_index', None)
        write_result(args.output, report)
        return 0
    except Exception as exc:
        report['status'] = 'failed'
        report['failure_type'] = type(exc).__name__
        write_result(args.output, report)
        print(json.dumps(dict(event='failed', exception_type=type(exc).__name__)), flush=True)
        return 1
    finally:
        if backend is not None and original_processor is not None:
            backend.processor = original_processor
        for image in images:
            image.close()


if __name__ == '__main__':
    raise SystemExit(main())
