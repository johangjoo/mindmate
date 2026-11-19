"""기존 로컬 2B/4B 체크포인트를 공통 조건에서 실행한다. 다운로드/CPU fallback 없음."""
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import sys
import time

from ..backend import ROOT,configure_local_caches,environment,local_model_identity
from .backend import DEFAULT_MODEL
from proactive_v1.model_paths import qwen4b_model_path

PROJECT=ROOT.parents[1]
MODEL_4B=PROJECT/'proactive_v1/runtime/huggingface/hub/models--Qwen--Qwen3-VL-4B-Instruct/snapshots/ebb281ec70b05090aa6165b016eac8ec08e71b17'


def image_content(frames: list[dict]) -> list[dict]:
    """라벨/파일명은 메시지에 넣지 않고 실제 시각을 이미지 앞에 붙인다."""
    if len(frames) not in (1,3):raise ValueError('one or three frames required')
    if any(not math.isfinite(f['timestamp']) for f in frames) or any(
        a['timestamp']>=b['timestamp'] for a,b in zip(frames,frames[1:])):
        raise ValueError('finite chronological timestamps required')
    window=10
    if len(frames)==3:
        span=frames[-1]['timestamp']-frames[0]['timestamp']
        window=min((5,10),key=lambda value:abs(value-span))
        middle=min((window/2,1),key=lambda value:abs(frames[-1]['timestamp']-frames[1]['timestamp']-value))
        if any(abs(f['timestamp']-frames[-1]['timestamp']-d)>.25 for f,d in zip(frames,(-window,-middle,0))):
            raise ValueError('B-5/B-10 frame offsets outside tolerance')
    labels=['T'] if len(frames)==1 else [f'T-{window}',f'T-{middle:g}','T']
    content=[]
    for label,frame in zip(labels,frames):
        content.extend([dict(type='text',text=f'{label}: capture_time={frame["timestamp"]:.3f}s; relative_to_T={frame["timestamp"]-frames[-1]["timestamp"]:+.3f}s'),dict(type='image')])
    return content


class DiagnosticBackend:
    def __init__(self, model: str, quantization: str,*,max_pixels: int = 262144) -> None:
        if model not in ('2b','4b') or quantization not in ('fp16','nf4'):
            raise ValueError('unsupported configuration')
        if model=='4b' and quantization!='nf4':raise ValueError('4B FP16 exceeds the 8GB experiment budget')
        configure_local_caches()
        os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
        # 이미 설치된 프로젝트 내부 의존성만 사용한다.
        sys.path.insert(0,str(PROJECT/'proactive_v1/runtime/vlm-deps'))
        import torch
        from transformers import AutoProcessor,BitsAndBytesConfig,Qwen3VLForConditionalGeneration
        if not torch.cuda.is_available():raise RuntimeError('CUDA required')
        path=DEFAULT_MODEL if model=='2b' else Path(qwen4b_model_path(MODEL_4B))
        if not path.is_dir():raise FileNotFoundError(path)
        torch.manual_seed(20261027)
        weights=local_model_identity(path)
        start=time.perf_counter()
        options=dict(dtype=torch.float16,device_map={'':0},attn_implementation='sdpa',local_files_only=True)
        if quantization=='nf4':
            options['quantization_config']=BitsAndBytesConfig(load_in_4bit=True,bnb_4bit_quant_type='nf4',
                bnb_4bit_use_double_quant=True,bnb_4bit_compute_dtype=torch.float16)
        self.processor=AutoProcessor.from_pretrained(str(path),min_pixels=4096,max_pixels=max_pixels,local_files_only=True)
        self.model=Qwen3VLForConditionalGeneration.from_pretrained(str(path),**options).eval()
        self.device='cuda'
        torch.cuda.synchronize()
        self.metadata=dict(model=model,quantization=quantization,model_path=str(path),revision=path.name,
            local_model_files=weights,real_model=True,environment=environment(),
            bitsandbytes=importlib.metadata.version('bitsandbytes'),seed=20261027,do_sample=False,
            repetition_penalty=1.1,min_pixels=4096,max_pixels=max_pixels,max_new_tokens=640,
            attention='sdpa',compute_dtype='float16',load_seconds=time.perf_counter()-start,
            device_map={k:str(v) for k,v in self.model.hf_device_map.items()},
            is_loaded_in_4bit=bool(getattr(self.model,'is_loaded_in_4bit',False)),
            linear4bit_modules=sum(type(m).__name__=='Linear4bit' for m in self.model.modules()),
            parameter_devices=sorted({str(p.device) for p in self.model.parameters()}),
            free_total_cuda_bytes=list(torch.cuda.mem_get_info()),
            timing='synchronized wall time including images, processor, transfer, generation and decode')

    def infer(self, prompt: str, *, frames: list[dict] | None = None, text_input: str | None = None,
              max_new_tokens: int = 640) -> dict:
        import torch
        from PIL import Image
        frames=frames or []
        if bool(frames)==bool(text_input):raise ValueError('provide exactly images or text')
        torch.cuda.synchronize();started=time.perf_counter();images=[]
        result=dict(raw='',error=None,input_tokens=0,output_tokens=0,peak_allocated_mb=0.,peak_reserved_mb=0.,
            allocated_before_mb=torch.cuda.memory_allocated()/1024**2,
            reserved_before_mb=torch.cuda.memory_reserved()/1024**2)
        torch.cuda.reset_peak_memory_stats()
        try:
            content=image_content(frames) if frames else [dict(type='text',text=text_input)]
            for f in frames:
                with Image.open(f['_path']) as source:images.append(source.convert('RGB'))
            messages=[dict(role='system',content=prompt),dict(role='user',content=content)]
            text=self.processor.apply_chat_template(messages,tokenize=False,add_generation_prompt=True)
            result.update(messages=messages,prompt_sha256=hashlib.sha256(text.encode()).hexdigest())
            options=dict(text=[text],return_tensors='pt')
            if images:options['images']=images
            loaded=time.perf_counter()
            inputs=self.processor(**options)
            processed=time.perf_counter()
            inputs=inputs.to(self.device)
            torch.cuda.synchronize();transferred=time.perf_counter()
            result.update(input_tokens=inputs['input_ids'].shape[-1],image_sizes=[list(im.size) for im in images],
                image_grid_thw=inputs['image_grid_thw'].tolist() if images else [])
            with torch.inference_mode():
                output=self.model.generate(**inputs,do_sample=False,max_new_tokens=max_new_tokens,repetition_penalty=1.1)
            torch.cuda.synchronize();generated_at=time.perf_counter()
            generated=output[0,inputs['input_ids'].shape[-1]:]
            result.update(raw=self.processor.decode(generated,skip_special_tokens=True),output_tokens=len(generated),
                hit_token_limit=len(generated)>=max_new_tokens)
            result['phase_s']=dict(image_and_template=loaded-started,processor=processed-loaded,
                transfer=transferred-processed,generation=generated_at-transferred,decode=time.perf_counter()-generated_at)
        except (RuntimeError,ValueError,OSError) as error:
            result['error']=type(error).__name__+': '+str(error)[:500]
        finally:
            for im in images:im.close()
            torch.cuda.synchronize()
            result.update(latency_s=time.perf_counter()-started,peak_allocated_mb=torch.cuda.max_memory_allocated()/1024**2,
                peak_reserved_mb=torch.cuda.max_memory_reserved()/1024**2)
        return result
