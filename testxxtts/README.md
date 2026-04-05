# XTTSv2 Test Sandbox

This folder is a self-contained XTTSv2 voice-cloning test area for Windows.

## What this folder does

- Creates an isolated virtual environment for XTTSv2.
- Installs Coqui TTS and its Python dependencies.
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
- `sample_sentences.ko.txt`: shared Korean comparison lines
- `setup.ps1`: creates `.venv` and installs dependencies
- `synthesize.ps1`: runs batch synthesis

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

## Notes

- XTTSv2 is the older baseline in this repo. Use it to compare naturalness and voice similarity against F5-TTS.
- If generation is too slow, that is expected relative to F5-TTS.
- If CUDA is not detected, the script will fall back to CPU and become much slower.
- The setup script pins `setuptools<81` and `bangla==0.0.2` because current Windows/Python 3.9 installs break on newer transitive packages.
