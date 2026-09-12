$ErrorActionPreference = "Stop"

$experimentDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$drive = $experimentDir.Substring(0, 1).ToLowerInvariant()
$tail = $experimentDir.Substring(2).Replace("\", "/")
$wslExperimentDir = "/mnt/$drive$tail"

wsl.exe -d Ubuntu-22.04 -- bash -lc "cd '$wslExperimentDir' && bash scripts/smoke_runtime.sh"
if ($LASTEXITCODE -ne 0) {
    throw "CosyVoice smoke test failed with exit code $LASTEXITCODE"
}
