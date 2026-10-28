"""기존 실험 환경의 고정 Qwen 체크포인트. A/B 모두 같은 단일 이미지 경로를 사용한다."""
import hashlib
import time
from pathlib import Path

from ..backend import ROOT,MODEL_ID,QwenBackend
from .schema import DECISION_PROMPT,OBSERVATION_PROMPT,input_text

REVISION='89644892e4d85e24eaac8bacfd4f463576704203'
DEFAULT_MODEL=ROOT/'.cache/huggingface/hub/models--Qwen--Qwen3-VL-2B-Instruct/snapshots'/REVISION


class ABBackend(QwenBackend):
    def __init__(self, *, model_path: Path = DEFAULT_MODEL, max_pixels: int = 262144,
                 max_new_tokens: int = 640, device: str = 'cuda') -> None:
        if not model_path.is_dir():
            raise FileNotFoundError('existing local checkpoint required: '+str(model_path))
        super().__init__(model_id=str(model_path),max_pixels=max_pixels,max_new_tokens=max_new_tokens,device=device)
        import torch
        torch.manual_seed(20261027)
        self.metadata.update(upstream_model=MODEL_ID,upstream_revision=REVISION if model_path.resolve()==DEFAULT_MODEL.resolve() else None,
            seed=20261027,temperature=None,top_p=None,repetition_penalty=1.1,observation_max_new_tokens=256,
            prompts=dict(decision=DECISION_PROMPT,observation=OBSERVATION_PROMPT),
            timing='wall time: image open/convert + processor + device transfer + generation + decode + CUDA synchronize',
            memory_definition='allocated peak includes model; reserved peak is shared process allocator cache, not per-condition required VRAM',
            network='local checkpoint only',system_cost='decision plus newly generated causal observations; warmup separate')

    def infer(self, path: str, timestamp: float, history: list[dict], *, observation: bool = False,
              decision_prompt: str | None = None, observation_prompt: str | None = None) -> dict:
        import torch
        from PIL import Image
        if self.device=='cuda':
            torch.cuda.synchronize()
        started=time.perf_counter()
        result=dict(raw='',error=None,input_tokens=0,output_tokens=0,peak_allocated_mb=0.0,peak_reserved_mb=0.0)
        image=None
        try:
            if self.device=='cuda':
                result.update(allocated_before_mb=torch.cuda.memory_allocated()/1024**2,
                              reserved_before_mb=torch.cuda.memory_reserved()/1024**2)
                torch.cuda.reset_peak_memory_stats()
            with Image.open(path) as source:
                image=source.convert('RGB')
            prompt=(OBSERVATION_PROMPT if observation_prompt is None else observation_prompt) if observation else (
                DECISION_PROMPT if decision_prompt is None else decision_prompt)
            # A/B 메시지는 past_observations의 값 외에는 동일하다.
            content=[dict(type='image'),dict(type='text',text=input_text(timestamp,history))]
            messages=[dict(role='system',content=prompt),dict(role='user',content=content)]
            text=self.processor.apply_chat_template(messages,tokenize=False,add_generation_prompt=True)
            result['prompt_sha256']=hashlib.sha256(text.encode()).hexdigest()
            inputs=self.processor(text=[text],images=[image],return_tensors='pt').to(self.device)
            result['input_tokens']=inputs['input_ids'].shape[-1]
            result['image_size']=list(image.size)
            result['image_grid_thw']=inputs['image_grid_thw'].tolist()
            token_limit=256 if observation else self.max_new_tokens
            with torch.inference_mode():
                output=self.model.generate(**inputs,do_sample=False,max_new_tokens=token_limit,repetition_penalty=1.1)
            generated=output[0,inputs['input_ids'].shape[-1]:]
            result.update(raw=self.processor.decode(generated,skip_special_tokens=True),output_tokens=len(generated),
                          hit_token_limit=len(generated)>=token_limit)
        except (RuntimeError,ValueError,OSError) as error:
            result['error']=type(error).__name__+': '+str(error)[:500]
        finally:
            if image is not None:
                image.close()
            if self.device=='cuda':
                torch.cuda.synchronize()
                result.update(peak_allocated_mb=torch.cuda.max_memory_allocated()/1024**2,
                              peak_reserved_mb=torch.cuda.max_memory_reserved()/1024**2)
                result['allocated_peak_increase_mb']=result['peak_allocated_mb']-result['allocated_before_mb']
                result['reserved_peak_increase_mb']=result['peak_reserved_mb']-result['reserved_before_mb']
            result['latency_s']=time.perf_counter()-started
        return result
