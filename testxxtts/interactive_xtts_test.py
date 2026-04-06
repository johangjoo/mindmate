from __future__ import annotations

import argparse
import io
import json
import sys
import time
from pathlib import Path
import wave

import numpy as np
import winsound

from synthesize_xtts import (
    configure_local_tts_home,
    patch_torch_load_for_xtts,
    resolve_device,
    verify_transformers_compatibility,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Interactive XTTS latency test with cached voice conditioning."
    )
    parser.add_argument(
        "--speaker-wav",
        nargs="+",
        help="One or more reference WAV files. If omitted, auto-detect from refs/.",
    )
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
        help="Optional directory where generated WAVs and session log are written.",
    )
    parser.add_argument(
        "--speed",
        type=float,
        default=1.0,
        help="Speech speed multiplier.",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=0.75,
        help="Sampling temperature for XTTS GPT generation.",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=50,
        help="Top-k sampling parameter.",
    )
    parser.add_argument(
        "--top-p",
        type=float,
        default=0.85,
        help="Top-p sampling parameter.",
    )
    parser.add_argument(
        "--repetition-penalty",
        type=float,
        default=10.0,
        help="Repetition penalty for XTTS GPT generation.",
    )
    parser.add_argument(
        "--max-ref-length",
        type=int,
        default=30,
        help="Maximum reference audio length in seconds used by XTTS.",
    )
    parser.add_argument(
        "--gpt-cond-len",
        type=int,
        default=6,
        help="Conditioning audio length in seconds for XTTS GPT.",
    )
    parser.add_argument(
        "--gpt-cond-chunk-len",
        type=int,
        default=6,
        help="Conditioning chunk length in seconds for XTTS GPT.",
    )
    parser.add_argument(
        "--no-play",
        action="store_true",
        help="Generate files only and do not play them back.",
    )
    return parser.parse_args()


def prompt_loop() -> str | None:
    try:
        return input("xtts> ").strip()
    except EOFError:
        return None
    except KeyboardInterrupt:
        print()
        return None


def build_output_path(output_dir: Path, sequence: int) -> Path:
    return output_dir / f"xtts_live_{sequence:03d}.wav"


def append_session_log(log_path: Path, row: dict[str, object]) -> None:
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def resolve_speaker_wavs(raw_speaker_wavs: list[str] | None) -> list[str]:
    if raw_speaker_wavs:
        return [str(Path(item).resolve()) for item in raw_speaker_wavs]

    refs_dir = Path(__file__).resolve().parent / "refs"
    preferred = refs_dir / "johangjoo.wav"
    if preferred.exists():
        print(f"[live] auto speaker={preferred}")
        return [str(preferred.resolve())]

    candidates = sorted(path for path in refs_dir.glob("*.wav") if path.is_file())
    if not candidates:
        raise SystemExit(
            "No reference WAV found in .\\refs. Add a WAV file there or pass --speaker-wav."
        )

    joined = ", ".join(path.name for path in candidates)
    print(f"[live] auto speakers={joined}")
    return [str(path.resolve()) for path in candidates]


def wav_to_memory_bytes(wav: np.ndarray, sample_rate: int) -> bytes:
    pcm = np.asarray(wav, dtype=np.float32)
    pcm = np.clip(pcm, -1.0, 1.0)
    pcm_int16 = (pcm * 32767.0).astype(np.int16)

    with io.BytesIO() as buffer:
        with wave.open(buffer, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(pcm_int16.tobytes())
        return buffer.getvalue()


def main() -> None:
    args = parse_args()
    speaker_wavs = resolve_speaker_wavs(args.speaker_wav)
    output_dir = Path(args.output_dir).resolve() if args.output_dir else None
    session_log = output_dir / "session.jsonl" if output_dir else None
    if output_dir:
        output_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = configure_local_tts_home()

    verify_transformers_compatibility()
    patch_torch_load_for_xtts()

    from TTS.api import TTS
    from TTS.utils.audio.numpy_transforms import save_wav

    device = resolve_device(args.device)
    print(f"[live] device={device}")
    print(f"[live] cache={cache_dir}")
    print(f"[live] loading model={args.model_name}")
    model_load_start = time.perf_counter()
    tts = TTS(model_name=args.model_name, progress_bar=False).to(device)
    xtts_model = tts.synthesizer.tts_model
    sample_rate = tts.synthesizer.tts_config.audio.output_sample_rate
    model_load_ms = (time.perf_counter() - model_load_start) * 1000
    print(f"[live] model loaded in {model_load_ms:.0f} ms")

    print("[live] preparing speaker conditioning")
    cond_start = time.perf_counter()
    gpt_cond_latent, speaker_embedding = xtts_model.get_conditioning_latents(
        audio_path=speaker_wavs,
        max_ref_length=args.max_ref_length,
        gpt_cond_len=args.gpt_cond_len,
        gpt_cond_chunk_len=args.gpt_cond_chunk_len,
    )
    cond_ms = (time.perf_counter() - cond_start) * 1000
    print(f"[live] speaker conditioning ready in {cond_ms:.0f} ms")
    print("[live] enter text and press Enter")
    print("[live] commands: /reload, /stats, /quit")

    sequence = 1
    synth_history_ms: list[float] = []
    while True:
        text = prompt_loop()
        if text is None or text.lower() in {"/quit", "/exit"}:
            print("[live] session ended")
            return

        if not text:
            continue

        if text.lower() == "/reload":
            print("[live] recomputing speaker conditioning")
            cond_start = time.perf_counter()
            gpt_cond_latent, speaker_embedding = xtts_model.get_conditioning_latents(
                audio_path=speaker_wavs,
                max_ref_length=args.max_ref_length,
                gpt_cond_len=args.gpt_cond_len,
                gpt_cond_chunk_len=args.gpt_cond_chunk_len,
            )
            cond_ms = (time.perf_counter() - cond_start) * 1000
            print(f"[live] speaker conditioning ready in {cond_ms:.0f} ms")
            continue

        if text.lower() == "/stats":
            if not synth_history_ms:
                print("[live] no utterances yet")
            else:
                average_ms = sum(synth_history_ms) / len(synth_history_ms)
                print(
                    "[live] "
                    f"count={len(synth_history_ms)} "
                    f"avg_synth={average_ms:.0f} ms "
                    f"last_synth={synth_history_ms[-1]:.0f} ms"
                )
            continue

        synth_start = time.perf_counter()
        result = xtts_model.inference(
            text=text,
            language=args.language,
            gpt_cond_latent=gpt_cond_latent,
            speaker_embedding=speaker_embedding,
            temperature=args.temperature,
            top_k=args.top_k,
            top_p=args.top_p,
            repetition_penalty=args.repetition_penalty,
            speed=args.speed,
            enable_text_splitting=False,
        )
        synth_ms = (time.perf_counter() - synth_start) * 1000
        synth_history_ms.append(synth_ms)

        wav_duration_sec = len(result["wav"]) / sample_rate
        row = {
            "sequence": sequence,
            "text": text,
            "device": device,
            "language": args.language,
            "sample_rate": sample_rate,
            "wav_duration_sec": round(wav_duration_sec, 3),
            "synthesis_ms": round(synth_ms, 1),
        }

        save_ms = 0.0
        out_path: Path | None = None
        if output_dir:
            out_path = build_output_path(output_dir, sequence)
            save_start = time.perf_counter()
            save_wav(wav=result["wav"], path=str(out_path), sample_rate=sample_rate)
            save_ms = (time.perf_counter() - save_start) * 1000
            row["output"] = str(out_path)
            row["save_ms"] = round(save_ms, 1)
            row["total_to_file_ms"] = round(synth_ms + save_ms, 1)
            append_session_log(session_log, row)

        status = (
            f"saved={out_path.name} save={save_ms:.0f} ms "
            if out_path is not None
            else "ephemeral "
        )
        print("[live] " f"{status}synth={synth_ms:.0f} ms audio={wav_duration_sec:.2f} s")

        if not args.no_play:
            play_start = time.perf_counter()
            wav_bytes = wav_to_memory_bytes(result["wav"], sample_rate)
            winsound.PlaySound(wav_bytes, winsound.SND_MEMORY)
            play_ms = (time.perf_counter() - play_start) * 1000
            print(f"[live] playback finished in {play_ms:.0f} ms")

        sequence += 1


if __name__ == "__main__":
    sys.exit(main())
