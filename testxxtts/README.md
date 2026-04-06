# XTTSv2 Test Sandbox

This folder is a self-contained XTTSv2 voice-cloning test area for Windows.

## What this folder does

- Creates an isolated virtual environment for XTTSv2.
- Installs Coqui TTS and its Python dependencies.
- Pins `transformers==4.47.1` because newer releases break XTTSv2 at import time or runtime.
- Generates one WAV file per input line using the same reference voice.

## Official references

- Coqui TTS repository: https://github.com/coqui-ai/TTS
- XTTSv2 Python example: https://github.com/coqui-ai/TTS
- Latest tested release in GitHub Releases: v0.22.0

## Local assumptions

- Python: `3.9.x`
- FFmpeg: already available on this machine at `C:\ffmpeg\bin\ffmpeg.exe`
- GPU: optional, the script will use CUDA when `torch.cuda.is_available()` returns true

## Folder layout

- `refs/`: put your clean reference voice WAV files here
- `outputs/`: generated WAVs land here
- `model_cache/`: local XTTS model cache for this sandbox
- `sample_sentences.ko.txt`: shared Korean comparison lines
- `setup.ps1`: creates `.venv` and installs dependencies
- `synthesize.ps1`: runs batch synthesis
- `interactive_xtts_test.ps1`: starts an interactive latency test loop without saving files by default

## Recommended reference audio

- 10 to 30 seconds
- clean recording
- no background music
- stable volume
- one speaker only

## First-time setup

```powershell
cd C:\Mindmate\testxxtts
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

CPU only:

```powershell
cd C:\Mindmate\testxxtts
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -CpuOnly
```

## Put your voice file here

Example:

```text
C:\Mindmate\testxxtts\refs\my_voice.wav
```

## Run a batch test

```powershell
cd C:\Mindmate\testxxtts
powershell -ExecutionPolicy Bypass -File .\synthesize.ps1 `
  -SpeakerWav .\refs\my_voice.wav `
  -TextFile .\sample_sentences.ko.txt `
  -Language ko
```

## Run a single sentence

```powershell
cd C:\Mindmate\testxxtts
powershell -ExecutionPolicy Bypass -File .\synthesize.ps1 `
  -SpeakerWav .\refs\my_voice.wav `
  -Text "안녕하세요. 저는 민드메이트의 음성 테스트입니다." `
  -Language ko
```

## Run an interactive latency test

This mode loads XTTS once, computes speaker conditioning once, and then waits for text input.
It plays speech directly from memory and does not save files unless `-OutputDir` is provided.

```powershell
cd C:\Mindmate\testxxtts
powershell -ExecutionPolicy Bypass -File .\interactive_xtts_test.ps1
```

Useful commands while running:

- `/stats`: print average synthesis latency
- `/reload`: recompute speaker conditioning from the reference WAVs
- `/quit`: exit the session

## Notes

- XTTSv2 is the older baseline in this repo. Use it to compare naturalness and voice similarity against F5-TTS.
- If generation is too slow, that is expected relative to F5-TTS.
- If CUDA is not detected, the script will fall back to CPU and become much slower.
- The setup script pins `setuptools<81`, `bangla==0.0.2`, and `transformers==4.47.1` for current Windows/Python 3.9 XTTS compatibility.
- XTTS model downloads are cached under `C:\Mindmate\testxxtts\model_cache\tts`, not `%LOCALAPPDATA%`.
- If XTTS fails with a `transformers` import error, rerun `.\setup.ps1` to restore the pinned version.
- The `librosa` / `pkg_resources` warning is noisy but not the cause of the XTTS failure shown above.
