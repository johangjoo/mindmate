from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd
from dotenv import load_dotenv

try:
    import winsound
except ImportError:  # pragma: no cover - Windows benchmark first
    winsound = None


load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    parser = argparse.ArgumentParser(
        description="whisper.cpp -> GPT-5 -> TTS 지연시간 비교용 벤치마크"
    )
    parser.add_argument("--language", default="ko")
    parser.add_argument("--samplerate", type=int, default=16000)
    parser.add_argument("--channels", type=int, default=1)
    parser.add_argument("--no-play", action="store_true")
    parser.add_argument(
        "--system-prompt",
        default="질문에 짧고 실용적으로 답하세요. 필요한 경우만 간단히 설명하세요.",
    )
    args = parser.parse_args()

    api_key = required_env("OPENAI_API_KEY")
    whisper_cli = Path(
        os.getenv(
            "WHISPER_CPP_CLI",
            str(PROJECT_ROOT / "tools" / "whisper.cpp" / "build" / "bin" / "Release" / "whisper-cli.exe"),
        )
    )
    whisper_model = Path(
        os.getenv(
            "WHISPER_CPP_MODEL",
            str(PROJECT_ROOT / "tools" / "whisper.cpp" / "ggml-small.bin"),
        )
    )
    whisper_vad_model = os.getenv(
        "WHISPER_CPP_VAD_MODEL",
        str(PROJECT_ROOT / "tools" / "whisper.cpp" / "ggml-silero-v6.2.0.bin"),

        
    ).strip()
    text_model = os.getenv("OPENAI_TEXT_MODEL", "gpt-5").strip()
    tts_model = os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts").strip()
    tts_voice = os.getenv("OPENAI_TTS_VOICE", "alloy").strip()

    ensure_exists(whisper_cli, "whisper.cpp CLI")
    ensure_exists(whisper_model, "whisper.cpp 모델")
    if whisper_vad_model:
        ensure_exists(Path(whisper_vad_model), "whisper.cpp VAD 모델")

    print("비교 경로: whisper.cpp -> GPT-5 -> TTS")
    print(f"whisper-cli: {whisper_cli}")
    print(f"whisper model: {whisper_model}")
    print(f"text model: {text_model}")
    print(f"tts model: {tts_model} / voice: {tts_voice}")
    print("Enter를 누르면 녹음을 시작합니다.")
    input()

    print("녹음 중입니다. 다시 Enter를 누르면 종료합니다.")
    audio, recorded_seconds = record_until_enter(
        samplerate=args.samplerate,
        channels=args.channels,
    )
    print(f"녹음 종료: {recorded_seconds:.2f}초")

    with tempfile.TemporaryDirectory(prefix="mindmate-whisper-bench-") as tmp_dir_raw:
        tmp_dir = Path(tmp_dir_raw)
        input_wav = tmp_dir / "input.wav"
        transcript_base = tmp_dir / "transcript"
        tts_wav = tmp_dir / "tts.wav"

        write_wav(
            path=input_wav,
            pcm16=audio,
            samplerate=args.samplerate,
            channels=args.channels,
        )

        stt_started = time.perf_counter()
        transcript = transcribe_with_whisper_cpp(
            cli_path=whisper_cli,
            model_path=whisper_model,
            input_wav=input_wav,
            output_base=transcript_base,
            language=args.language,
            vad_model_path=Path(whisper_vad_model) if whisper_vad_model else None,
        )
        stt_elapsed = time.perf_counter() - stt_started
        print(f"\n[전사] {transcript}")

        llm_started = time.perf_counter()
        answer = generate_text_response(
            api_key=api_key,
            model=text_model,
            system_prompt=args.system_prompt,
            user_text=transcript,
        )
        llm_elapsed = time.perf_counter() - llm_started
        print(f"\n[GPT 응답] {answer}")

        tts_started = time.perf_counter()
        synthesize_speech(
            api_key=api_key,
            model=tts_model,
            voice=tts_voice,
            text=answer,
            output_wav=tts_wav,
        )
        tts_elapsed = time.perf_counter() - tts_started

        print("\n[지연시간]")
        print(f"- 녹음 길이: {recorded_seconds:.3f}s")
        print(f"- whisper.cpp 전사: {stt_elapsed:.3f}s")
        print(f"- GPT 응답 생성: {llm_elapsed:.3f}s")
        print(f"- TTS 생성: {tts_elapsed:.3f}s")
        print(f"- 총 처리시간(전사+생성+합성): {stt_elapsed + llm_elapsed + tts_elapsed:.3f}s")

        if not args.no_play:
            play_wav(tts_wav)
        else:
            print(f"\n[TTS 파일 저장] {tts_wav}")


def record_until_enter(samplerate: int, channels: int) -> tuple[np.ndarray, float]:
    chunks: list[np.ndarray] = []

    def callback(indata: np.ndarray, frames: int, time_info: object, status: sd.CallbackFlags) -> None:
        if status:
            return
        chunks.append(indata.copy())

    started = time.perf_counter()
    with sd.InputStream(
        samplerate=samplerate,
        channels=channels,
        dtype="int16",
        callback=callback,
    ):
        input()
    elapsed = time.perf_counter() - started

    if not chunks:
        raise RuntimeError("녹음된 오디오가 없습니다.")

    audio = np.concatenate(chunks, axis=0)
    return audio, elapsed


def write_wav(path: Path, pcm16: np.ndarray, samplerate: int, channels: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(samplerate)
        wf.writeframes(pcm16.astype(np.int16).tobytes())


def transcribe_with_whisper_cpp(
    cli_path: Path,
    model_path: Path,
    input_wav: Path,
    output_base: Path,
    language: str,
    vad_model_path: Path | None,
) -> str:
    cmd = [
        str(cli_path),
        "-m",
        str(model_path),
        "-f",
        str(input_wav),
        "-l",
        language,
        "-nt",
        "-otxt",
        "-of",
        str(output_base),
        "-np",
    ]
    if vad_model_path is not None:
        cmd.extend(["--vad", "-vm", str(vad_model_path)])

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "whisper.cpp 전사에 실패했습니다.\n"
            f"stdout:\n{result.stdout}\n\nstderr:\n{result.stderr}"
        )

    transcript_path = output_base.with_suffix(".txt")
    if not transcript_path.exists():
        raise RuntimeError(f"전사 결과 파일이 생성되지 않았습니다: {transcript_path}")

    transcript = transcript_path.read_text(encoding="utf-8", errors="replace").strip()
    if not transcript:
        raise RuntimeError("전사 결과가 비어 있습니다.")
    return transcript


def generate_text_response(api_key: str, model: str, system_prompt: str, user_text: str) -> str:
    payload = {
        "model": model,
        "input": [
            {
                "role": "system",
                "content": [{"type": "input_text", "text": system_prompt}],
            },
            {
                "role": "user",
                "content": [{"type": "input_text", "text": user_text}],
            },
        ],
    }
    response = openai_json_request(
        url="https://api.openai.com/v1/responses",
        api_key=api_key,
        payload=payload,
    )

    text = extract_response_text(response)
    if not text:
        raise RuntimeError(f"Responses API에서 텍스트를 찾지 못했습니다: {json.dumps(response, ensure_ascii=False)}")
    return text


def synthesize_speech(api_key: str, model: str, voice: str, text: str, output_wav: Path) -> None:
    payload = {
        "model": model,
        "voice": voice,
        "input": text,
        "response_format": "wav",
    }

    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        "https://api.openai.com/v1/audio/speech",
        data=data,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            audio_bytes = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"TTS 호출 실패: {exc.code}\n{detail}") from exc

    output_wav.write_bytes(audio_bytes)


def openai_json_request(url: str, api_key: str, payload: dict[str, object]) -> dict[str, object]:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"OpenAI API 호출 실패: {exc.code}\n{detail}") from exc


def extract_response_text(response: dict[str, object]) -> str:
    output_text = response.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    texts: list[str] = []
    output = response.get("output", [])
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            content = item.get("content", [])
            if not isinstance(content, list):
                continue
            for entry in content:
                if not isinstance(entry, dict):
                    continue
                text = entry.get("text")
                if isinstance(text, str) and text.strip():
                    texts.append(text.strip())
    return "\n".join(texts).strip()


def play_wav(path: Path) -> None:
    print(f"\n[TTS 재생] {path}")
    if winsound is None:
        print("winsound를 사용할 수 없는 환경이라 자동 재생은 건너뜁니다.")
        return
    winsound.PlaySound(str(path), winsound.SND_FILENAME)


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} 환경변수가 필요합니다.")
    return value


def ensure_exists(path: Path, label: str) -> None:
    if not path.exists():
        raise RuntimeError(f"{label} 파일이 없습니다: {path}")


if __name__ == "__main__":
    main()
