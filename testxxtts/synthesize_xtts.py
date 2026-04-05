from __future__ import annotations

import argparse
import json
from pathlib import Path

import torch
from TTS.api import TTS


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


def main() -> None:
    args = parse_args()
    texts = load_texts(args)
    speaker_wavs = [str(Path(item).resolve()) for item in args.speaker_wav]
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    device = resolve_device(args.device)
    print(f"[xtts] device={device}")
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
