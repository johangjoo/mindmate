"""Comparison runner for the unchanged desktop VLM snapshot. No DB, TTS or reminders."""
import argparse
import json
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'snapshot'))


def fit_image(image):
    from PIL import Image
    result = image.convert('RGB')
    result.thumbnail((640, 640), Image.Resampling.LANCZOS)
    return result


def read_images(paths):
    from PIL import Image
    images = []
    for path in paths:
        with Image.open(path) as source:
            images.append(fit_image(source))
    return images


def capture(camera):
    import cv2
    from PIL import Image
    cap = cv2.VideoCapture(camera)
    if not cap.isOpened():
        raise RuntimeError('Camera could not be opened')
    frames, times = [], []
    start = time.perf_counter()
    try:
        while len(frames) < 3:
            ok, frame = cap.read()
            now = time.perf_counter()
            if not ok:
                raise RuntimeError('Camera frame unavailable')
            # Discard initial exposure settling, then fresh frames at 0/5/10 s.
            if now - start < 2:
                continue
            if not times or now - times[0] >= 5 * len(frames):
                frames.append(fit_image(Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))))
                times.append(now)
                print(f'Captured {len(frames)}/3', file=sys.stderr, flush=True)
        return frames, [round(t - times[0], 4) for t in times]
    finally:
        cap.release()


class GenerateProbe:
    """Optional timing wrapper; forwards generation arguments unchanged."""
    def __init__(self, model, metrics, decoder=None):
        self.model, self.metrics, self.decoder = model, metrics, decoder

    def generate(self, *args, **kwargs):
        import torch
        torch.cuda.synchronize()
        start = time.perf_counter()
        result = self.model.generate(*args, **kwargs)
        torch.cuda.synchronize()
        count = kwargs['input_ids'].shape[-1]
        self.metrics.update(generation_s=time.perf_counter() - start,
                            input_tokens=int(count), output_tokens=int(result.shape[-1] - count))
        if self.decoder is not None:
            self.metrics['raw_response'] = self.decoder(result[0, count:], skip_special_tokens=True)
        return result


def request_frames(images):
    # Benchmark replay timestamps, not a claim about current user presence.
    now = time.time()
    return [dict(timestamp=now + offset, image=image)
            for offset, image in zip((-10, -5, 0), images)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', required=True, help='Existing local Qwen3-VL-4B-Instruct directory')
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--images', nargs=3, metavar=('T_MINUS_10', 'T_MINUS_5', 'T'))
    inputs.add_argument('--camera', type=int)
    parser.add_argument('--repeat', type=int, default=3)
    parser.add_argument('--profile', action='store_true', help='Add CUDA synchronization and generation/token diagnostics')
    parser.add_argument('--save-raw', action='store_true', help='With --profile, include raw model text in the local result for invalid-JSON diagnosis')
    parser.add_argument('--output', type=Path, default=HERE / 'outputs/result.json')
    parser.add_argument('--save-frames', type=Path, help='Optional local frame export for exactly matched YSI input')
    args = parser.parse_args()
    if not 1 <= args.repeat <= 100:
        parser.error('--repeat must be 1..100')
    if args.save_raw and not args.profile:
        parser.error('--save-raw requires --profile')

    from proactive.vlm_server import QwenBackend
    import torch
    start = time.perf_counter()
    backend = QwenBackend(args.model)
    backend.load()
    torch.cuda.synchronize()
    load_s = time.perf_counter() - start
    metrics = {}
    if args.profile:
        backend.model = GenerateProbe(backend.model, metrics, backend.processor.decode if args.save_raw else None)
    # Model load is separate. None of these image/collection steps is inference.
    start = time.perf_counter()
    if args.images:
        images, offsets = read_images(args.images), [-10, -5, 0]
    else:
        images, offsets = capture(args.camera)
    collection_s = time.perf_counter() - start
    if args.save_frames:
        args.save_frames.mkdir(parents=True, exist_ok=True)
        for index, image in enumerate(images):
            image.save(args.save_frames / f'{index}.png')
    report = dict(source='unchanged desktop QwenBackend', model_load_s=load_s,
                  collection_s=collection_s, capture_offsets_s=offsets,
                  image_sizes=[list(image.size) for image in images],
                  profile=args.profile, raw_saved=args.save_raw, gpu=torch.cuda.get_device_name(0),
                  repeated_same_images=True, samples=[])
    try:
        for i in range(args.repeat):
            metrics.clear()
            torch.cuda.synchronize()
            start = time.perf_counter()
            row = dict(index=i + 1, first_after_load=i == 0)
            try:
                row['prediction'] = backend.infer(request_frames(images))
                p = row['prediction']
                row['opportunity'] = p['person_count'] == 1 and p['attention'] == 'CASUAL' and p['decision'] == 'ASK_PERMISSION'
            except Exception as exc:
                row['error_type'] = type(exc).__name__
            torch.cuda.synchronize()
            row.update(analysis_s=time.perf_counter() - start, **metrics)
            report['samples'].append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
    finally:
        for image in images:
            image.close()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return 1 if any('error_type' in row for row in report['samples']) else 0


if __name__ == '__main__':
    raise SystemExit(main())
