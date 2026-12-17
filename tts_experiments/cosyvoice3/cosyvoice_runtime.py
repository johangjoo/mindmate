from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterator


PINNED_SOURCE_COMMIT = "074ca6dc9e80a2f424f1f74b48bdd7d3fea531cc"
MODEL_ID = "FunAudioLLM/Fun-CosyVoice3-0.5B-2512"
MODEL_DIRECTORY_NAME = "Fun-CosyVoice3-0.5B"
DEFAULT_PROMPT_TEXT = "希望你以后能够做的比我还好呦。"
SYSTEM_PROMPT = "You are a helpful assistant."


@dataclass(slots=True, frozen=True)
class RuntimePaths:
    root: Path
    source: Path
    model: Path
    venv: Path


@dataclass(slots=True)
class SynthesisMetrics:
    mode: str
    text: str
    output_path: str
    sample_rate: int
    chunks: int
    samples: int
    model_load_seconds: float
    speaker_registration_seconds: float
    first_chunk_seconds: float
    synthesis_seconds: float
    audio_seconds: float
    real_time_factor: float
    cuda_peak_memory_mb: float | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def experiment_root() -> Path:
    return Path(__file__).resolve().parent


def resolve_runtime_paths() -> RuntimePaths:
    default_root = Path.home() / ".local" / "share" / "mindmate" / "cosyvoice3"
    root = Path(os.environ.get("MINDMATE_COSYVOICE_RUNTIME", default_root)).expanduser().resolve()
    source = Path(os.environ.get("COSYVOICE_SOURCE_DIR", root / "CosyVoice")).expanduser().resolve()
    model = Path(os.environ.get("COSYVOICE_MODEL_DIR", root / "models" / MODEL_DIRECTORY_NAME)).expanduser().resolve()
    venv = Path(os.environ.get("COSYVOICE_VENV_DIR", root / ".venv")).expanduser().resolve()
    return RuntimePaths(root=root, source=source, model=model, venv=venv)


def require_runtime(paths: RuntimePaths) -> None:
    required = [
        paths.source / "cosyvoice" / "cli" / "cosyvoice.py",
        paths.source / "third_party" / "Matcha-TTS",
        paths.model / "cosyvoice3.yaml",
    ]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        formatted = "\n".join(f"- {path}" for path in missing)
        raise RuntimeError(
            "CosyVoice runtime is incomplete. Run scripts/setup_runtime.sh first.\n"
            f"Missing:\n{formatted}"
        )


def disable_hf_deepspeed_autoload() -> None:
    try:
        import transformers.integrations.deepspeed as hf_deepspeed
    except Exception:
        return

    # The training venv needs DeepSpeed installed, but Hugging Face imports it
    # while loading inference-only classes and can hit a circular import with
    # the current DeepSpeed/Transformers combination. CosyVoice inference does
    # not use DeepSpeed, so keep it hidden on this path only.
    hf_deepspeed.is_deepspeed_available = lambda: False


def import_runtime(paths: RuntimePaths) -> tuple[Any, Any, Any]:
    require_runtime(paths)
    sys.path.insert(0, str(paths.source))
    sys.path.insert(0, str(paths.source / "third_party" / "Matcha-TTS"))

    import torch
    import torchaudio

    # The official speech tokenizer selects CUDA whenever PyTorch sees a GPU.
    # On Blackwell, the pinned ORT/cuDNN combination falls back slowly; this
    # adapter keeps only the lightweight prompt encoder on CPU.
    import onnxruntime

    original_session = onnxruntime.InferenceSession

    def cpu_prompt_session(*args: Any, **kwargs: Any) -> Any:
        providers = kwargs.get("providers")
        if providers and "CUDAExecutionProvider" in providers:
            kwargs["providers"] = ["CPUExecutionProvider"]
        return original_session(*args, **kwargs)

    onnxruntime.InferenceSession = cpu_prompt_session
    disable_hf_deepspeed_autoload()
    # The installed WeText normalizer only reads en/zh TN files, but its default
    # snapshot_download fetches all languages on each startup (including blocked assets).
    # Use the explicitly provisioned, complete TN cache without changing model weights.
    cache = os.environ.get('MINDMATE_WETEXT_CACHE', '').strip()
    if cache:
        folder = Path(cache).expanduser().resolve()
        required = [folder / lang / 'tn' / name for lang in ('en', 'zh')
                    for name in ('tagger.fst', 'verbalizer.fst')]
        required.append(folder / 'zh/tn/verbalizer_remove_erhua.fst')
        if any(not p.is_file() or p.stat().st_size == 0 for p in required):
            raise RuntimeError('Provision the complete WeText en/zh TN cache before starting TTS')
        import wetext.wetext as wetext_impl
        def cached_snapshot(model_id, *args, **kwargs):
            if model_id != 'pengzhendong/wetext':
                raise ValueError('Unexpected WeText asset repository')
            return str(folder)
        wetext_impl.snapshot_download = cached_snapshot
    from cosyvoice.cli.cosyvoice import AutoModel

    return torch, torchaudio, AutoModel


def load_model(paths: RuntimePaths) -> tuple[Any, Any, Any, float]:
    torch, torchaudio, auto_model = import_runtime(paths)
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is not available inside WSL/Linux.")

    started = time.perf_counter()
    model = auto_model(
        model_dir=str(paths.model),
        load_trt=False,
        load_vllm=False,
        fp16=True,
    )
    return model, torch, torchaudio, time.perf_counter() - started


def default_prompt_audio(paths: RuntimePaths) -> Path:
    return paths.source / "asset" / "zero_shot_prompt.wav"


def normalize_instruction(instruction: str) -> str:
    cleaned = instruction.strip()
    if not cleaned:
        raise ValueError("instruct mode requires a non-empty instruction")
    if not cleaned.startswith(SYSTEM_PROMPT):
        cleaned = f"{SYSTEM_PROMPT} {cleaned}"
    if not cleaned.endswith("<|endofprompt|>"):
        cleaned = f"{cleaned}<|endofprompt|>"
    return cleaned


def register_speaker(
    model: Any,
    *,
    mode: str,
    speaker_id: str,
    prompt_audio: Path,
    prompt_text: str,
    instruct: str = "",
) -> float:
    if not prompt_audio.exists():
        raise FileNotFoundError(f"Reference audio not found: {prompt_audio}")
    if mode == "zero_shot":
        registration_prompt = f"{SYSTEM_PROMPT}<|endofprompt|>{prompt_text.strip()}"
    elif mode == "instruct":
        registration_prompt = normalize_instruction(instruct)
    else:
        raise ValueError(f"Unsupported mode: {mode}")

    started = time.perf_counter()
    model.add_zero_shot_spk(registration_prompt, str(prompt_audio), speaker_id)
    return time.perf_counter() - started


def synthesis_chunks(
    model: Any,
    *,
    mode: str,
    text: str,
    prompt_audio: Path,
    prompt_text: str,
    instruct: str,
    speaker_id: str,
    stream: bool,
) -> Iterator[dict[str, Any]]:
    if not prompt_audio.exists():
        raise FileNotFoundError(f"Reference audio not found: {prompt_audio}")
    if mode == "zero_shot":
        conditioned_prompt = f"{SYSTEM_PROMPT}<|endofprompt|>{prompt_text.strip()}"
        yield from model.inference_zero_shot(
            text,
            conditioned_prompt,
            str(prompt_audio),
            zero_shot_spk_id=speaker_id,
            stream=stream,
        )
        return
    if mode == "instruct":
        yield from model.inference_instruct2(
            text,
            normalize_instruction(instruct),
            str(prompt_audio),
            zero_shot_spk_id=speaker_id,
            stream=stream,
        )
        return
    raise ValueError(f"Unsupported mode: {mode}")


def synthesize_to_file(
    model: Any,
    torch: Any,
    torchaudio: Any,
    *,
    model_load_seconds: float,
    speaker_registration_seconds: float,
    speaker_id: str,
    mode: str,
    text: str,
    output_path: Path,
    prompt_audio: Path,
    prompt_text: str = DEFAULT_PROMPT_TEXT,
    instruct: str = "",
    stream: bool = True,
) -> SynthesisMetrics:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    torch.cuda.reset_peak_memory_stats()
    started = time.perf_counter()
    first_chunk_seconds: float | None = None
    chunks = []

    for item in synthesis_chunks(
        model,
        mode=mode,
        text=text,
        prompt_audio=prompt_audio,
        prompt_text=prompt_text,
        instruct=instruct,
        speaker_id=speaker_id,
        stream=stream,
    ):
        speech = item["tts_speech"].detach().cpu()
        if speech.ndim == 1:
            speech = speech.unsqueeze(0)
        if first_chunk_seconds is None:
            first_chunk_seconds = time.perf_counter() - started
        chunks.append(speech)

    synthesis_seconds = time.perf_counter() - started
    if not chunks:
        raise RuntimeError("CosyVoice returned no audio chunks")

    waveform = torch.cat(chunks, dim=-1)
    torchaudio.save(str(output_path), waveform, model.sample_rate)
    samples = int(waveform.shape[-1])
    audio_seconds = samples / model.sample_rate
    peak_mb = torch.cuda.max_memory_allocated() / (1024 * 1024)
    metrics = SynthesisMetrics(
        mode=mode,
        text=text,
        output_path=str(output_path),
        sample_rate=int(model.sample_rate),
        chunks=len(chunks),
        samples=samples,
        model_load_seconds=round(model_load_seconds, 4),
        speaker_registration_seconds=round(speaker_registration_seconds, 4),
        first_chunk_seconds=round(first_chunk_seconds or synthesis_seconds, 4),
        synthesis_seconds=round(synthesis_seconds, 4),
        audio_seconds=round(audio_seconds, 4),
        real_time_factor=round(synthesis_seconds / audio_seconds, 4),
        cuda_peak_memory_mb=round(peak_mb, 2),
    )
    output_path.with_suffix(".json").write_text(
        json.dumps(metrics.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return metrics
