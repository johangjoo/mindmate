from __future__ import annotations

import argparse
import json
from pathlib import Path

from cosyvoice_runtime import (
    DEFAULT_PROMPT_TEXT,
    default_prompt_audio,
    load_model,
    register_speaker,
    resolve_runtime_paths,
    synthesize_to_file,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run one Korean CosyVoice 3 synthesis experiment.")
    parser.add_argument(
        "--text",
        default="안녕하세요. 마인드메이트 음성 합성 실험을 시작합니다.",
    )
    parser.add_argument("--mode", choices=("zero_shot", "instruct"), default="zero_shot")
    parser.add_argument("--instruct", default="")
    parser.add_argument("--prompt-audio", type=Path)
    parser.add_argument("--prompt-text", default=DEFAULT_PROMPT_TEXT)
    parser.add_argument("--prompt-text-file", type=Path)
    parser.add_argument("--speaker-id", default="mindmate_smoke")
    parser.add_argument("--output", type=Path, default=Path("outputs/smoke.wav"))
    parser.add_argument("--no-stream", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    paths = resolve_runtime_paths()
    prompt_audio = (args.prompt_audio or default_prompt_audio(paths)).expanduser().resolve()
    prompt_text = args.prompt_text
    if args.prompt_text_file:
        prompt_text = args.prompt_text_file.expanduser().resolve().read_text(encoding="utf-8").strip()
    output_path = args.output.expanduser().resolve()

    model, torch, torchaudio, load_seconds = load_model(paths)
    registration_seconds = register_speaker(
        model,
        mode=args.mode,
        speaker_id=args.speaker_id,
        prompt_audio=prompt_audio,
        prompt_text=prompt_text,
        instruct=args.instruct,
    )
    metrics = synthesize_to_file(
        model,
        torch,
        torchaudio,
        model_load_seconds=load_seconds,
        speaker_registration_seconds=registration_seconds,
        speaker_id=args.speaker_id,
        mode=args.mode,
        text=args.text,
        output_path=output_path,
        prompt_audio=prompt_audio,
        prompt_text=prompt_text,
        instruct=args.instruct,
        stream=not args.no_stream,
    )
    print(json.dumps(metrics.to_dict(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
