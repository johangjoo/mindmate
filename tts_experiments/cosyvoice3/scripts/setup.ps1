$ErrorActionPreference = "Stop"

$experimentDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$drive = $experimentDir.Substring(0, 1).ToLowerInvariant()
$tail = $experimentDir.Substring(2).Replace("\", "/")
$wslExperimentDir = "/mnt/$drive$tail"

wsl.exe -d Ubuntu-22.04 -u root -- bash -lc "apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y python3.10-venv python3.10-dev ffmpeg sox libsox-dev git git-lfs build-essential pkg-config"
if ($LASTEXITCODE -ne 0) {
    throw "WSL system dependency setup failed with exit code $LASTEXITCODE"
}

wsl.exe -d Ubuntu-22.04 -- bash -lc "cd '$wslExperimentDir' && bash scripts/setup_runtime.sh"
if ($LASTEXITCODE -ne 0) {
    throw "CosyVoice setup failed with exit code $LASTEXITCODE"
}
