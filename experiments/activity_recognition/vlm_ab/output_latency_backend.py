"""동일 generate 경로에서 CUDA 동기화 wall time을 측정한다. 순수 prefill 계측은 아님."""
import hashlib
import time
from collections.abc import Callable

from .root_cause import FOCUSED_POLICY
from .root_cause_backend import DiagnosticBackend,image_content
from .output_latency import parse_output,prompts


class FirstTokenProbe:
    """첫 생성 토큰 뒤의 callback. 중단 판정은 언제나 False다."""
    def __init__(self, synchronize: Callable, clock: Callable = time.perf_counter) -> None:
        self.synchronize=synchronize;self.clock=clock;self.first_time=None;self.first_length=None

    def __call__(self, input_ids, scores, **kwargs) -> bool:
        if self.first_time is None:
            self.synchronize();self.first_time=self.clock();self.first_length=input_ids.shape[-1]
        return False


class LatencyBackend(DiagnosticBackend):
    def __init__(self) -> None:
        super().__init__('4b','nf4')
        self.prompt_counts={name:dict(system_tokens=len(self.processor.tokenizer.encode(prompt,add_special_tokens=False)),
            policy_tokens=len(self.processor.tokenizer.encode(FOCUSED_POLICY,add_special_tokens=False)),
            contract_tokens=len(self.processor.tokenizer.encode(prompt[len(FOCUSED_POLICY):],add_special_tokens=False)))
            for name,prompt in prompts().items()}

    def measure(self, frames: list[dict], format_name: str, *, probe_first: bool = True) -> dict:
        import torch
        from PIL import Image
        from transformers import StoppingCriteriaList
        prompt=prompts()[format_name];content=image_content(frames)
        if len(frames)!=3:raise ValueError('latency study requires exactly three B-10 frames')
        phases={};images=[];messages=[];text='';ids=[]
        result=dict(raw='',prediction=None,error=None,input_tokens=0,output_tokens=0,hit_token_limit=False,
                    format=format_name,probe_first=probe_first,phase_s=phases,**self.prompt_counts[format_name])
        torch.cuda.synchronize();torch.cuda.reset_peak_memory_stats()
        started=last=time.perf_counter()
        try:
            for frame in frames:
                with Image.open(frame['_path']) as source:images.append(source.convert('RGB'))
            now=time.perf_counter();phases['image_load_rgb']=now-last;last=now
            messages=[dict(role='system',content=prompt),dict(role='user',content=content)]
            text=self.processor.apply_chat_template(messages,tokenize=False,add_generation_prompt=True)
            now=time.perf_counter();phases['chat_template']=now-last;last=now
            inputs=self.processor(text=[text],images=images,return_tensors='pt')
            now=time.perf_counter();phases['processor_joint']=now-last;last=now
            result.update(input_tokens=inputs['input_ids'].shape[-1],image_grid_thw=inputs['image_grid_thw'].tolist())
            inputs=inputs.to(self.device)
            torch.cuda.synchronize();now=time.perf_counter();phases['gpu_transfer']=now-last;last=now
            probe=FirstTokenProbe(torch.cuda.synchronize)
            options=dict(do_sample=False,max_new_tokens=640,repetition_penalty=1.1)
            if probe_first:options['stopping_criteria']=StoppingCriteriaList([probe])
            generation_start=time.perf_counter()
            with torch.inference_mode():output=self.model.generate(**inputs,**options)
            torch.cuda.synchronize();generation_end=time.perf_counter()
            phases['generate']=generation_end-generation_start
            phases['ttft_generate']=None if probe.first_time is None else probe.first_time-generation_start
            phases['decode_after_first']=None if probe.first_time is None else generation_end-probe.first_time
            result['ttft_request_s']=None if probe.first_time is None else probe.first_time-started
            result['first_generated_length']=probe.first_length
            generated=output[0,result['input_tokens']:]
            ids=generated.tolist()
            result.update(raw=self.processor.decode(generated,skip_special_tokens=True),output_tokens=len(ids),
                          hit_token_limit=len(ids)>=640)
            now=time.perf_counter();phases['text_decode']=now-generation_end;last=now
            parsed,error=parse_output(result['raw'],format_name)
            result.update(prediction=parsed,error=error)
            now=time.perf_counter();phases['json_parse']=now-last
        except (RuntimeError,ValueError,OSError) as error:
            result.update(error=type(error).__name__+': '+str(error)[:500],prediction=None)
        finally:
            for im in images:im.close()
            torch.cuda.synchronize();ended=time.perf_counter()
            result.update(total_s=ended-started,peak_allocated_mib=torch.cuda.max_memory_allocated()/1024**2,
                          peak_reserved_mib=torch.cuda.max_memory_reserved()/1024**2)
        # Diagnostic tokenization/serialization is outside the measured request path.
        result.update(messages=messages,prompt_sha256=hashlib.sha256(text.encode()).hexdigest(),
            prompt_text_tokens=len(self.processor.tokenizer.encode(text,add_special_tokens=False)),
            generated_token_ids=ids,input_images=[dict(path=f['_path'],timestamp=f['timestamp'],sha256=f['sha256']) for f in frames])
        if probe_first and result.get('first_generated_length') is not None:
            if result['first_generated_length']!=result['input_tokens']+1:raise RuntimeError('TTFT callback is not first generated token')
        return result
