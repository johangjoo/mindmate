"""Explicit live/fixture providers and append-only usage accounting for LongMindMemEval."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import time
import threading
import subprocess

import httpx
import tiktoken
from jinja2 import Environment, StrictUndefined
from tokenizers import Tokenizer


def dumps(value):
    return json.dumps(value, ensure_ascii=False, default=str, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(dumps(value).encode('utf-8')).hexdigest()


def save_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding='utf-8')


class Journal:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=False)
        self.rows = []
        self.event_id = 'setup'

    def append(self, kind, **values):
        row = dict(kind=kind, event_id=self.event_id, **values)
        with (self.directory / 'journal.jsonl').open('a', encoding='utf-8') as f:
            f.write(dumps(row) + '\n')
            f.flush()
        self.rows.append(row)
        return row


class TokenBudget:
    """Qwen receives exactly this rendered prompt via raw=True; no Ollama template."""
    def __init__(self, tokenizer_dir=None):
        self.encoding = tiktoken.get_encoding('o200k_base')
        self.tokenizer = self.template = None
        if tokenizer_dir is None:
            return
        directory = Path(tokenizer_dir)
        self.tokenizer = Tokenizer.from_file(str(directory / 'tokenizer.json'))
        config = json.loads((directory / 'tokenizer_config.json').read_text(encoding='utf-8'))
        env = Environment(undefined=StrictUndefined)
        env.globals['raise_exception'] = lambda message: (_ for _ in ()).throw(ValueError(message))
        self.template = env.from_string(config['chat_template'])
        self.encoding = tiktoken.get_encoding('o200k_base')

    def render(self, messages):
        if self.template is None:
            raise ValueError('Local inference tokenizer not configured for this API-only run')
        return self.template.render(messages=messages, tools=None, add_generation_prompt=True,
                                    enable_thinking=False)

    def count(self, messages, local=False):
        if local:
            if self.tokenizer is None:
                raise ValueError('Local inference tokenizer not configured for this API-only run')
            return len(self.tokenizer.encode(self.render(messages), add_special_tokens=False).ids)
        # Estimated Chat Completions envelope; actual usage always replaces estimates for billing.
        return 3 + sum(3 + len(self.encoding.encode(m['role'])) +
                       len(self.encoding.encode(m['content'], disallowed_special=())) for m in messages)


def usd(usage, rate, *, no_cache=False):
    cached = 0 if no_cache else (usage.get('cached_tokens') or 0)
    if not 0 <= cached <= usage['input_tokens']:
        raise ValueError('Cached input must be a subset of input tokens')
    return ((usage['input_tokens'] - cached) * rate.get('input', 0) +
            cached * rate.get('cached_input', rate.get('input', 0)) +
            usage['output_tokens'] * rate.get('output', 0)) / 1_000_000


class PowerSampler:
    """Whole GPU board power estimate; not CPU/wall-socket energy."""
    def __enter__(self):
        self.samples = []
        self.stop = threading.Event()
        def sample():
            while not self.stop.is_set():
                try:
                    text = subprocess.check_output(
                        ['nvidia-smi', '--query-gpu=power.draw', '--format=csv,noheader,nounits'],
                        text=True, timeout=2, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    self.samples.append((time.monotonic(), sum(float(x) for x in text.splitlines())))
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass
                self.stop.wait(0.5)
        self.thread = threading.Thread(target=sample, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join(timeout=3)

    def energy(self, seconds):
        return (sum(w for _, w in self.samples) / len(self.samples) * seconds / 3_600_000
                if self.samples else None)


class Provider:
    def __init__(self, protocol, budget, journal, *, live=False, ollama_url='http://127.0.0.1:11434'):
        self.protocol, self.budget, self.journal = protocol, budget, journal
        self.live, self.ollama_url = live, ollama_url.rstrip('/')
        self._client = None

    @property
    def client(self):
        if not self.live:
            raise RuntimeError('Network model client forbidden in fixture mode')
        if self._client is None:
            from openai import OpenAI
            self._client = OpenAI(max_retries=0, timeout=240)
        return self._client

    def spec(self, model):
        for row in self.protocol['models']:
            if model in (row['id'], row.get('snapshot_preferred')):
                return row
        raise ValueError('Model outside frozen protocol')

    def chat(self, model, messages, purpose, *, json_mode=False, fixture=None, max_output=None):
        spec = self.spec(model)
        local = spec['id'].startswith('qwen')
        resolved = spec.get('snapshot_preferred', spec['id'])
        limit = max_output or spec['output_limit']
        context = spec.get('num_ctx', 1_050_000 if spec['id']=='gpt-5.5' else 128_000)
        estimate = self.budget.count(messages, local)
        if estimate > spec.get('max_input_tokens', context):
            raise ValueError('Input exceeds model input limit; refusing truncation')
        if estimate + limit + 512 > context:
            raise ValueError('Input exceeds model context budget; refusing truncation')
        request_id = len(self.journal.rows)
        self.journal.append('request', request_id=request_id, purpose=purpose, model=resolved,
                            messages=messages, json_mode=json_mode, output_limit=limit,
                            input_estimate=estimate, live=self.live)
        start = time.monotonic()
        energy = None
        try:
            if not self.live:
                text = dumps(fixture) if json_mode else str(fixture)
                usage = dict(input_tokens=estimate, output_tokens=len(self.budget.encoding.encode(text)),
                             cached_tokens=0, reasoning_tokens=0)
                finish, response_model = 'stop', resolved
            elif local:
                with PowerSampler() as power:
                    response = httpx.post(self.ollama_url + '/api/generate', timeout=600,
                        json=dict(model=resolved, prompt=self.budget.render(messages), raw=True,
                                  stream=False, think=False, format='json' if json_mode else '',
                                  keep_alive='5m', options=dict(num_ctx=context, num_predict=limit,
                                  temperature=spec['temperature'], seed=spec['seed'])))
                    response.raise_for_status()
                    data = response.json()
                energy = power.energy(time.monotonic()-start)
                text, finish = data['response'], data.get('done_reason')
                response_model = data['model']
                usage = dict(input_tokens=data['prompt_eval_count'], output_tokens=data['eval_count'],
                             cached_tokens=data.get('prompt_eval_cached_count'), reasoning_tokens=None)
            else:
                kwargs = dict(model=resolved, messages=messages, max_completion_tokens=limit,
                              store=False, service_tier='default')
                if spec.get('temperature') is not None:
                    kwargs['temperature'] = spec['temperature']
                if spec.get('reasoning_effort'):
                    kwargs['reasoning_effort'] = spec['reasoning_effort']
                if json_mode:
                    kwargs['response_format'] = {'type':'json_object'}
                response = self.client.chat.completions.create(**kwargs)
                raw = response.usage.model_dump()
                usage = dict(input_tokens=raw['prompt_tokens'], output_tokens=raw['completion_tokens'],
                    cached_tokens=(raw.get('prompt_tokens_details') or {}).get('cached_tokens', 0),
                    reasoning_tokens=(raw.get('completion_tokens_details') or {}).get('reasoning_tokens', 0))
                choice = response.choices[0]
                text, finish, response_model = choice.message.content or '', choice.finish_reason, response.model
            rate = {} if local else dict(self.protocol['pricing_usd_per_million'][spec['id']])
            if spec['id']=='gpt-5.5' and usage['input_tokens'] > 272_000:
                rate = {k:v*(1.5 if k=='output' else 2) for k,v in rate.items()}
            self.journal.append('usage', request_id=request_id, purpose=purpose, model=response_model,
                usage=usage, usd=usd(usage, rate) if self.live else None,
                usd_zero_cache=usd(usage, rate, no_cache=True) if self.live else None,
                visible_output_tokens_o200k=len(self.budget.encoding.encode(text, disallowed_special=())),
                seconds=time.monotonic()-start, gpu_kwh_estimate=energy,
                simulated=not self.live, finish_reason=finish, response=text)
            if finish != 'stop':
                raise ValueError('Incomplete/refused model output; condition stopped without retry')
            return json.loads(text) if json_mode else text
        except Exception as exc:
            self.journal.append('call_error', request_id=request_id, error_type=type(exc).__name__,
                status_code=getattr(exc,'status_code',None),api_error_code=getattr(exc,'code',None))
            raise

    def embed(self, text):
        model = self.protocol['writer_reconciliation']['embedding']
        start = time.monotonic()
        if self.live:
            response = self.client.embeddings.create(model=model, input=text, dimensions=1536)
            vector, tokens = response.data[0].embedding, response.usage.prompt_tokens
        else:
            vector, tokens = [1.0] + [0.0]*1535, len(self.budget.encoding.encode(text))
        usage = dict(input_tokens=tokens, output_tokens=0, cached_tokens=0, reasoning_tokens=0)
        cost = usd(usage, self.protocol['pricing_usd_per_million'][model]) if self.live else None
        self.journal.append('usage', purpose='embedding', model=model, usage=usage, usd=cost,
                            usd_zero_cache=cost, seconds=time.monotonic()-start, simulated=not self.live,
                            source_text=text)
        return vector
