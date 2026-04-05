from __future__ import annotations

import argparse
import json
from pathlib import Path

from f5_tts.api import F5TTS


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Batch F5-TTS voice-cloning inference.")
    parser.add_argument("--ref-audio", required=True, help="Reference WAV file.")
    parser.add_argument(
        "--ref-text",
        default="",
        help="Transcript of the reference audio. Leave empty to trigger automatic transcription.",
    )
    parser.add_argument("--text", help="Single sentence to synthesize.")
    parser.add_argument("--text-file", help="UTF-8 text file, one sentence per line.")
    parser.add_argument("--model", default="F5TTS_v1_Base", help="F5-TTS model name.")
    parser.add_argument(
        "--device",
        default="",
        help="Optional explicit device string such as cuda or cpu.",
    )
    parser.add_argument(
        "--output-dir",
        default="outputs",
        help="Directory where WAVs and manifest.json are written.",
    )
    parser.add_argument(
        "--remove-silence",
        action="store_true",
        help="Trim silence from generated files.",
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


def main() -> None:
    args = parse_args()
    texts = load_texts(args)
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    runtime_device = args.device or None
    print(f"[f5] loading model={args.model} device={runtime_device or 'auto'}")
    engine = F5TTS(model=args.model, device=runtime_device)

    manifest: list[dict[str, str]] = []
    for index, text in enumerate(texts, start=1):
        out_path = output_dir / f"f5_{index:02d}.wav"
        print(f"[f5] generating {out_path.name}")
        engine.infer(
            ref_file=str(Path(args.ref_audio).resolve()),
            ref_text=args.ref_text,
            gen_text=text,
            file_wave=str(out_path),
            remove_silence=args.remove_silence,
        )
        manifest.append(
            {
                "index": str(index),
                "text": text,
                "output": str(out_path),
                "model": args.model,
                "ref_audio": str(Path(args.ref_audio).resolve()),
                "ref_text": args.ref_text,
            }
        )

    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[f5] wrote {len(manifest)} files to {output_dir}")


if __name__ == "__main__":
    main()
