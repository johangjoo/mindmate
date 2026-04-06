from __future__ import annotations

import argparse
import importlib
import json
import os
from pathlib import Path

import torch

REQUIRED_TRANSFORMERS_SYMBOLS = (
    "BeamSearchScorer",
    "ConstrainedBeamSearchScorer",
    "GenerationConfig",
    "GenerationMixin",
    "LogitsProcessorList",
    "StoppingCriteriaList",
)


def configure_local_tts_home() -> Path:
    root = Path(__file__).resolve().parent
    cache_root = root / "model_cache"
    cache_root.mkdir(parents=True, exist_ok=True)
    os.environ["TTS_HOME"] = str(cache_root)
    return cache_root / "tts"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Batch XTTSv2 voice-cloning inference.")
    parser.add_argument(
        "--speaker-wav",
        nargs="+",
        required=True,
        help="One or more reference WAV files.",
    )
    parser.add_argument("--text", help="Single sentence to synthesize.")
    parser.add_argument("--text-file", help="UTF-8 text file, one sentence per line.")
    parser.add_argument("--language", default="ko", help="XTTS target language code.")
    parser.add_argument(
        "--model-name",
        default="tts_models/multilingual/multi-dataset/xtts_v2",
        help="Model name to load.",
    )
    parser.add_argument(
        "--device",
        choices=("auto", "cpu", "cuda"),
        default="auto",
        help="Force CPU/CUDA or let the script decide.",
    )
    parser.add_argument(
        "--output-dir",
        default="outputs",
        help="Directory where WAVs and manifest.json are written.",
    )
    return parser.parse_args()


def load_texts(args: argparse.Namespace) -> list[str]:
    texts: list[str] = []

    if args.text:
        texts.append(args.text.strip())

    if args.text_file:
        for line in Path(args.text_file).read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                texts.append(stripped)

    if not texts:
        raise SystemExit("Provide --text or --text-file.")

    return texts


def resolve_device(raw: str) -> str:
    if raw == "cpu":
        return "cpu"
    if raw == "cuda":
        if not torch.cuda.is_available():
            raise SystemExit("CUDA was requested but is not available.")
        return "cuda"
    return "cuda" if torch.cuda.is_available() else "cpu"


def verify_transformers_compatibility() -> None:
    try:
        transformers = importlib.import_module("transformers")
    except ImportError as exc:
        raise SystemExit(
            "transformers is not installed in the XTTS sandbox. Re-run .\\setup.ps1."
        ) from exc

    missing = [
        name for name in REQUIRED_TRANSFORMERS_SYMBOLS if not hasattr(transformers, name)
    ]
    if missing:
        version = getattr(transformers, "__version__", "unknown")
        raise SystemExit(
            "Unsupported transformers version for XTTS sandbox. "
            f"Found {version}; missing top-level symbols: {', '.join(missing)}. "
            "Re-run .\\setup.ps1."
        )

    if not hasattr(transformers.PreTrainedModel, "generate"):
        version = getattr(transformers, "__version__", "unknown")
        raise SystemExit(
            "Unsupported transformers version for XTTS sandbox. "
            f"Found {version}; PreTrainedModel.generate is missing. "
            "Re-run .\\setup.ps1."
        )


def patch_torch_load_for_xtts() -> None:
    if getattr(torch.load, "_xtts_compat_patched", False):
        return

    original_torch_load = torch.load

    def xtts_torch_load(*args, **kwargs):
        # XTTS checkpoints require full object unpickling on torch 2.6+.
        kwargs.setdefault("weights_only", False)
        return original_torch_load(*args, **kwargs)

    xtts_torch_load._xtts_compat_patched = True
    torch.load = xtts_torch_load


def main() -> None:
    args = parse_args()
    texts = load_texts(args)
    speaker_wavs = [str(Path(item).resolve()) for item in args.speaker_wav]
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = configure_local_tts_home()

    device = resolve_device(args.device)
    verify_transformers_compatibility()
    patch_torch_load_for_xtts()
    from TTS.api import TTS

    print(f"[xtts] device={device}")
    print(f"[xtts] cache={cache_dir}")
    print(f"[xtts] loading model={args.model_name}")
    tts = TTS(model_name=args.model_name, progress_bar=False).to(device)

    manifest: list[dict[str, str]] = []
    for index, text in enumerate(texts, start=1):
        out_path = output_dir / f"xtts_{index:02d}.wav"
        print(f"[xtts] generating {out_path.name}")
        tts.tts_to_file(
            text=text,
            speaker_wav=speaker_wavs,
            language=args.language,
            file_path=str(out_path),
            split_sentences=False,
        )
        manifest.append(
            {
                "index": str(index),
                "text": text,
                "output": str(out_path),
                "language": args.language,
                "device": device,
            }
        )

    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[xtts] wrote {len(manifest)} files to {output_dir}")


if __name__ == "__main__":
    main()
