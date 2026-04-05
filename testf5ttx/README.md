# F5-TTS Test Sandbox

This folder is a self-contained F5-TTS voice-cloning test area for Windows.

## What this folder does

- Creates an isolated virtual environment for F5-TTS.
- Installs the F5-TTS inference package.
- Generates one WAV file per input line with the same reference voice.

## Official references

- F5-TTS repository: https://github.com/SWivid/F5-TTS
- Inference guide: https://github.com/SWivid/F5-TTS/blob/main/src/f5_tts/infer/README.md

## Local assumptions

- Python: `3.12.x`
- FFmpeg: already available on this machine at `C:\ffmpeg\bin\ffmpeg.exe`
- GPU: strongly recommended

## Folder layout

- `refs/`: put your clean reference voice WAV files here
- `outputs/`: generated WAVs land here
- `sample_sentences.ko.txt`: shared Korean comparison lines
- `setup.ps1`: creates `.venv` and installs dependencies
- `synthesize.ps1`: runs batch synthesis

## Recommended reference audio

The upstream F5-TTS inference guide recommends:

- reference audio under about 12 seconds
- around 1 second of silence at the end
- clean single-speaker recording

If `ref_text` is empty, F5-TTS can transcribe the reference audio automatically, but that uses more memory.

## First-time setup

```powershell
cd C:\Mindmate\testf5ttx
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

CPU only:

```powershell
cd C:\Mindmate\testf5ttx
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -CpuOnly
```

## Put your voice file here

Example:

```text
C:\Mindmate\testf5ttx\refs\my_voice.wav
```

## Run a batch test

```powershell
cd C:\Mindmate\testf5ttx
powershell -ExecutionPolicy Bypass -File .\synthesize.ps1 `
  -RefAudio .\refs\my_voice.wav `
  -TextFile .\sample_sentences.ko.txt `
  -RefText ""
```

## Run a single sentence

```powershell
cd C:\Mindmate\testf5ttx
powershell -ExecutionPolicy Bypass -File .\synthesize.ps1 `
  -RefAudio .\refs\my_voice.wav `
  -Text "안녕하세요. 저는 민드메이트의 음성 테스트입니다." `
  -RefText ""
```

## Notes

- F5-TTS is the likely stronger final candidate, so use this folder to judge speed, naturalness, and similarity against XTTSv2.
- The package auto-downloads checkpoints from Hugging Face the first time you run inference.
- The first run is always slower because checkpoints and helper models are fetched on demand.
