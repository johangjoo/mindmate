"""V3.5의 세 프레임을 로컬 Qwen3-VL-4B-Instruct NF4에 전달한다."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import time

from .intent_protocol import validate_frames


BUNDLE = Path(__file__).resolve().parents[1]


def model_directory() -> Path:
    configured = os.environ.get('MINDMATE_VLM_MODEL_PATH', '').strip()
    if not configured:
        raise ValueError('Set MINDMATE_VLM_MODEL_PATH to the local Qwen3-VL-4B-Instruct directory.')
    path = (BUNDLE / Path(configured).expanduser()).resolve()
    if not path.is_dir():
        raise FileNotFoundError('MINDMATE_VLM_MODEL_PATH directory not found.')
    return path


def image_content(frames: list[dict]) -> list[dict]:
    validate_frames(frames)
    times = [frame['timestamp'] for frame in frames]
    window = min((5, 10), key=lambda value: abs(times[-1] - times[0] - value))
    middle = min((window / 2, 1), key=lambda value: abs(times[-1] - times[1] - value))
    content = []
    for label, timestamp in zip((f'T-{window}', f'T-{middle:g}', 'T'), times):
        caption = f'{label}: capture_time={timestamp:.3f}s; relative_to_T={timestamp - times[-1]:+.3f}s'
        content.extend([{'type': 'text', 'text': caption}, {'type': 'image'}])
    return content


class QwenBackend:
    def __init__(self, *, max_pixels: int) -> None:
        path = model_directory()
        import torch
        from transformers import AutoProcessor, BitsAndBytesConfig, Qwen3VLForConditionalGeneration

        if not torch.cuda.is_available():
            raise RuntimeError('CUDA is required for the local Qwen model.')
        torch.manual_seed(20261027)
        quantization = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
                                         bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.float16)
        started = time.perf_counter()
        self.processor = AutoProcessor.from_pretrained(path, min_pixels=4096, max_pixels=max_pixels,
                                                      local_files_only=True)
        self.model = Qwen3VLForConditionalGeneration.from_pretrained(
            path, dtype=torch.float16, device_map={'': 0}, attn_implementation='sdpa',
            quantization_config=quantization, local_files_only=True).eval()
        torch.cuda.synchronize()
        self.metadata = dict(model='4b', quantization='nf4', revision=path.name, real_model=True,
                             do_sample=False, repetition_penalty=1.1, min_pixels=4096,
                             max_pixels=max_pixels, load_seconds=time.perf_counter() - started)

    def infer(self, prompt: str, *, frames: list[dict], max_new_tokens: int) -> dict:
        from PIL import Image
        import torch

        started = time.perf_counter()
        messages = [{'role': 'system', 'content': prompt}, {'role': 'user', 'content': image_content(frames)}]
        text = self.processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        with ExitStack() as stack:
            images = []
            for frame in frames:
                with Image.open(frame['_path']) as source:
                    images.append(stack.enter_context(source.convert('RGB')))
            inputs = self.processor(text=[text], images=images, return_tensors='pt').to('cuda')
            with torch.inference_mode():
                output = self.model.generate(**inputs, do_sample=False, max_new_tokens=max_new_tokens,
                                             repetition_penalty=1.1)
        input_tokens = inputs['input_ids'].shape[-1]
        generated = output[0, input_tokens:]
        raw = self.processor.decode(generated, skip_special_tokens=True)
        return dict(raw=raw, error=None, input_tokens=input_tokens, output_tokens=len(generated),
                    hit_token_limit=len(generated) >= max_new_tokens, latency_s=time.perf_counter() - started,
                    prompt_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest())
