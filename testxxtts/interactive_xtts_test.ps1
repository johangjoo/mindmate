param(
    [string[]]$SpeakerWav,
    [string]$Language = "ko",
    [string]$Device = "auto",
    [string]$OutputDir,
    [switch]$NoPlay
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonPath = Join-Path $root ".venv\Scripts\python.exe"
$scriptPath = Join-Path $root "interactive_xtts_test.py"
$ttsHome = Join-Path $root "model_cache"

if (-not (Test-Path $pythonPath)) {
    throw "XTTS sandbox is not installed yet. Run .\setup.ps1 first."
}

if (-not (Test-Path $ttsHome)) {
    New-Item -ItemType Directory -Path $ttsHome | Out-Null
}
$env:TTS_HOME = $ttsHome

$argsList = @(
    $scriptPath,
    "--language", $Language,
    "--device", $Device
)

if ($OutputDir) {
    $resolvedOutputDir = Resolve-Path $OutputDir -ErrorAction SilentlyContinue | ForEach-Object { $_.Path }
    if (-not $resolvedOutputDir) {
        $resolvedOutputDir = Join-Path $root $OutputDir
    }
    $argsList += "--output-dir"
    $argsList += $resolvedOutputDir
}

if ($SpeakerWav) {
    $argsList += "--speaker-wav"
    foreach ($wav in $SpeakerWav) {
        $argsList += (Resolve-Path $wav).Path
    }
}

if ($NoPlay) {
    $argsList += "--no-play"
}

& $pythonPath @argsList
